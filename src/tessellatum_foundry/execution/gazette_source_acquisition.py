"""Concrete source-backed Gazette route acquisition stage.

The stage routes only the supplied stop sequence, obtains OSM way IDs from the
routing provider's provenance, then acquires those exact ways and restriction
relations. It never requests a city-wide extract.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from tessellatum_foundry.api.worker_identity import WorkerJobScope
from tessellatum_foundry.planning.gazette_route import resolve_road_names
from tessellatum_foundry.planning.route_review import (
    build_direction_review_queues,
    route_review_readiness,
)
from tessellatum_foundry.sources.openstreetmap import (
    DEFAULT_OVERPASS_ENDPOINT,
    acquire_current_ways,
    acquire_named_road_candidates,
    BoundingBox,
)

_ROUTE_MEDIA = "application/vnd.tessellatum.spatial-feature-collection+json"
_LEGS_MEDIA = "application/vnd.tessellatum.network-route-legs+json"
_WGS84 = {"authority": "EPSG", "code": 4326}
_ALLOWED_ROUTE_PARAMETERS = {
    "travel_profile", "objective", "round_trip",
    "max_route_distance_m", "max_route_duration_s",
}


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _ref(record: dict[str, Any]) -> dict[str, str]:
    checksum = record.get("checksum")
    if not isinstance(checksum, dict):
        raise ValueError("Stored Artifact has no checksum.")
    result = {
        "artifact_id": record.get("artifact_id"),
        "version": record.get("version"),
        "checksum": checksum.get("value"),
    }
    if any(not isinstance(value, str) or not value for value in result.values()):
        raise ValueError("Stored Artifact reference is incomplete.")
    return result


def _put(
    foundry: Any, *, artifact_id: str, content: bytes, created_by: str,
    media_type: str, format_name: str, role: str,
    metadata: dict[str, Any], rights: dict[str, Any] | None = None,
    spatial: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return foundry.store_artifact(
        artifact_id=artifact_id, version="1.0.0", content=content,
        created_by=created_by, media_type=media_type, format_name=format_name,
        spatial=spatial, rights=rights,
        metadata={"artifact_role": role, **metadata},
    )


def create_gazette_source_acquisition_handler(
    *,
    overpass_transport: Any | None = None,
    overpass_endpoint: str = DEFAULT_OVERPASS_ENDPOINT,
    overpass_timeout: float = 30.0,
):
    """Create a route-scoped source acquisition handler with injectable transport.

    The Foundry runtime must have a configured network_route_worker. Tests and
    controlled deployments should inject an Overpass transport; no network call
    is made merely by constructing this handler.
    """
    if not isinstance(overpass_endpoint, str) or not overpass_endpoint.startswith("https://"):
        raise ValueError("Overpass endpoint must use HTTPS.")
    if (
        isinstance(overpass_timeout, bool)
        or not isinstance(overpass_timeout, (int, float))
        or not 1 <= overpass_timeout <= 120
    ):
        raise ValueError("Overpass timeout must be between 1 and 120 seconds.")

    def source_acquisition(
        *, foundry: Any, scope: WorkerJobScope, artifacts: Any,
        request: dict[str, Any], checkpoint: dict[str, Any],
    ) -> dict[str, Any]:
        if foundry.network_route_runner is None:
            raise RuntimeError("Authenticated worker runtime has no network.route worker.")
        stops_ref = checkpoint.get("stops_artifact")
        if not isinstance(stops_ref, dict):
            raise ValueError("Route candidate stage did not persist the stops Artifact.")
        stops_record = foundry.get_artifact(stops_ref["artifact_id"], stops_ref["version"])
        if _ref(stops_record) != {
            key: stops_ref.get(key) for key in ("artifact_id", "version", "checksum")
        }:
            raise ValueError("Stops Artifact checksum does not match the checkpoint.")
        stops = json.loads(foundry.read_artifact(stops_record).decode("utf-8"))
        if not isinstance(stops, dict) or stops.get("type") != "FeatureCollection":
            raise ValueError("Stops Artifact is not a GeoJSON FeatureCollection.")

        parameters = request.get("route_parameters", {})
        if not isinstance(parameters, dict) or set(parameters) - _ALLOWED_ROUTE_PARAMETERS:
            raise ValueError("route_parameters contains unsupported network.route parameters.")
        cell = {
            "cell_id": f"gazette-route-{uuid.uuid4().hex}",
            "version": "1.0.0",
            "capability": {"capability_id": "network.route", "version": "1.0.0"},
            "inputs": {
                "stops": {
                    "source": "artifact",
                    "artifact": {
                        "artifact_id": stops_record["artifact_id"],
                        "version": stops_record["version"],
                    },
                }
            },
            "parameters": parameters,
            "output_contracts": {
                "route": {
                    "data_kind": "vector", "media_types": [_ROUTE_MEDIA],
                    "crs": _WGS84, "geometry_types": ["LineString", "MultiLineString"],
                },
                "legs": {"data_kind": "table", "media_types": [_LEGS_MEDIA]},
            },
        }
        capability = foundry.capabilities.get("network.route", "1.0.0")
        execution = foundry.network_route_runner.execute(
            cell=cell, capability=capability, actor_id=scope.worker_id,
        )
        run = execution.run
        if not isinstance(run, dict) or run.get("status") != "succeeded":
            raise RuntimeError("The network.route Run did not succeed; no OSM acquisition was attempted.")
        outputs = {
            item["output_port"]: item["artifact"]
            for item in run.get("outputs", [])
            if isinstance(item, dict) and isinstance(item.get("artifact"), dict)
        }
        if set(outputs) != {"route", "legs"}:
            raise RuntimeError("The network.route Run did not produce both required outputs.")
        route_record = foundry.get_artifact(
            outputs["route"]["artifact_id"], outputs["route"]["version"]
        )
        provenance = route_record.get("metadata", {}).get("provider_provenance", {})
        way_ids = provenance.get("osm_way_ids")
        if (
            not isinstance(way_ids, list) or not way_ids
            or any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in way_ids)
        ):
            raise RuntimeError("Routing provider supplied no valid OSM way IDs; source acquisition stopped.")

        extract = acquire_current_ways(
            way_ids, endpoint=overpass_endpoint, timeout=float(overpass_timeout),
            transport=overpass_transport,
        )
        acquisition = extract.acquisition
        acquisition_id = acquisition["acquisition_id"]
        parsed = checkpoint.get("parsed_route")
        if not isinstance(parsed, dict):
            raise ValueError("Parsed Gazette direction is missing from the checkpoint.")
        road_names = []
        for route_direction in parsed.get("directions", []):
            for instruction in route_direction.get("instructions", []):
                if instruction.get("instruction_type") == "road":
                    name = instruction.get("source_text")
                    if isinstance(name, str) and name.strip() and name.strip().casefold() not in {item.casefold() for item in road_names}:
                        road_names.append(name.strip())
        named_extract = None
        if road_names:
            coordinates = []
            for feature in stops.get("features", []):
                geometry = feature.get("geometry", {}) if isinstance(feature, dict) else {}
                point = geometry.get("coordinates") if geometry.get("type") == "Point" else None
                if isinstance(point, list) and len(point) >= 2:
                    coordinates.append((float(point[0]), float(point[1])))
            if len(coordinates) < 2:
                raise ValueError("At least two route anchors are required for bounded named-road discovery.")
            margin = 0.02
            bbox = BoundingBox(
                west=max(-180.0, min(point[0] for point in coordinates) - margin),
                south=max(-90.0, min(point[1] for point in coordinates) - margin),
                east=min(180.0, max(point[0] for point in coordinates) + margin),
                north=min(90.0, max(point[1] for point in coordinates) + margin),
            )
            named_extract = acquire_named_road_candidates(
                road_names, bbox, endpoint=overpass_endpoint,
                timeout=float(overpass_timeout), transport=overpass_transport,
            )
            by_osm_id = {
                feature.get("properties", {}).get("osm_id"): feature
                for feature in extract.feature_collection.get("features", [])
                if isinstance(feature, dict) and isinstance(feature.get("properties"), dict)
            }
            for feature in named_extract.feature_collection.get("features", []):
                osm_id = feature.get("properties", {}).get("osm_id")
                if osm_id in by_osm_id:
                    existing_properties = by_osm_id[osm_id]["properties"]
                    incoming_properties = feature.get("properties", {})
                    if incoming_properties.get("gazette_name_candidate") is True:
                        existing_properties["gazette_name_candidate"] = True
                        existing_properties["gazette_name_candidate_status"] = "unreviewed"
                    if incoming_properties.get("restriction_member_support") is True:
                        existing_properties["restriction_member_support"] = True
                else:
                    extract.feature_collection["features"].append(feature)
                    by_osm_id[osm_id] = feature
            existing_relation_ids = {
                relation.get("id") for relation in extract.restriction_relations
                if isinstance(relation, dict)
            }
            extract.restriction_relations.extend(
                relation for relation in named_extract.restriction_relations
                if isinstance(relation, dict) and relation.get("id") not in existing_relation_ids
            )
        rights = {
            "license_id": "ODbL-1.0",
            "attribution": acquisition["attribution"],
            "source_uri": acquisition["attribution_url"],
            "restrictions": [
                "Preserve ODbL attribution and assess share-alike obligations for derived databases."
            ],
        }
        base = f"gazette-job-{scope.job_id}-osm-{acquisition_id}"
        common = {
            "job_id": scope.job_id,
            "route_id": request["route_id"],
            "direction": request["direction"],
            "acquisition_id": acquisition_id,
            "retrieved_at": acquisition["retrieved_at"],
            "source_timestamp": acquisition.get("source_timestamp"),
            "query_sha256": acquisition["query_sha256"],
            "requested_osm_way_ids": acquisition["requested_osm_way_ids"],
            "gazette_named_road_names": road_names,
            "gazette_named_road_candidate_count": len(named_extract.acquisition["candidate_osm_way_ids"]) if named_extract else 0,
            "gazette_named_road_restriction_relation_count": named_extract.acquisition["restriction_relation_count"] if named_extract else 0,
        }
        raw_bundle = _canonical_json({
            "provider_route_way_acquisition": json.loads(extract.raw_response.decode("utf-8")),
            "gazette_named_road_acquisition": (
                json.loads(named_extract.raw_response.decode("utf-8")) if named_extract else None
            ),
        })
        raw = _put(
            foundry, artifact_id=f"{base}-raw", content=raw_bundle,
            created_by=scope.worker_id, media_type="application/json",
            format_name="foundry-combined-road-source-responses", role="raw_source_response",
            metadata=common, rights=rights,
        )
        roads = _put(
            foundry, artifact_id=f"{base}-roads",
            content=_canonical_json(extract.feature_collection),
            created_by=scope.worker_id,
            media_type=_ROUTE_MEDIA, format_name="geojson",
            role="derived_road_network",
            metadata={**common, "raw_artifact_ref": _ref(raw)},
            rights=rights,
            spatial={"kind": "vector", "crs": _WGS84, "geometry_types": ["LineString"]},
        )
        restrictions = _put(
            foundry, artifact_id=f"{base}-restrictions",
            content=_canonical_json({
                "type": "FeatureCollection", "features": extract.restriction_relations,
            }),
            created_by=scope.worker_id, media_type="application/json",
            format_name="overpass-restriction-relations",
            role="turn_restriction_relations",
            metadata={**common, "raw_artifact_ref": _ref(raw)},
            rights=rights,
        )
        manifest_doc = {
            **acquisition,
            "gazette_named_road_acquisition": named_extract.acquisition if named_extract else None,
            "artifact_refs": [_ref(raw), _ref(roads), _ref(restrictions)],
        }
        manifest = _put(
            foundry, artifact_id=f"{base}-manifest",
            content=_canonical_json(manifest_doc),
            created_by=scope.worker_id, media_type="application/json",
            format_name="foundry-osm-acquisition-manifest",
            role="acquisition_manifest", metadata=common, rights=rights,
        )

        roads_document = json.loads(foundry.read_artifact(roads).decode("utf-8"))
        parsed = checkpoint.get("parsed_route")
        if not isinstance(parsed, dict):
            raise ValueError("Parsed Gazette direction is missing from the checkpoint.")
        resolved = resolve_road_names(parsed, roads_document)
        queues = build_direction_review_queues(resolved)
        direction = request["direction"]
        selected_queues = [queue for queue in queues if queue.get("direction") == direction]
        if len(selected_queues) != 1:
            raise ValueError("Source resolution did not produce exactly one review queue for this direction.")
        queue = selected_queues[0]
        queue_ref_source = _ref(roads)
        queue_record = _put(
            foundry,
            artifact_id=f"gazette-job-{scope.job_id}-{direction}-road-review",
            content=_canonical_json(queue),
            created_by=scope.worker_id,
            media_type="application/json",
            format_name="foundry-gazette-route-review-queue",
            role="gazette_route_review_queue",
            metadata={
                "job_id": scope.job_id,
                "route_id": request["route_id"],
                "direction": direction,
                "review_status": queue["status"],
                "source_roads_artifact": queue_ref_source,
                "source_restrictions_artifact": _ref(restrictions),
                "source_manifest_artifact": _ref(manifest),
                "source_acquisition_id": acquisition_id,
            },
            rights=rights,
        )
        queue_ref = _ref(queue_record)
        all_refs = {
            "route": outputs["route"], "legs": outputs["legs"],
            "raw": _ref(raw), "roads": _ref(roads),
            "restrictions": _ref(restrictions), "manifest": _ref(manifest),
            "road_review_queue": queue_ref,
        }
        return {
            "outcome": "continue",
            "checkpoint_updates": {
                "route_run_id": run["run_id"],
                "route_output_artifacts": {"route": outputs["route"], "legs": outputs["legs"]},
                "osm_artifacts": {
                    key: value for key, value in all_refs.items()
                    if key in {"raw", "roads", "restrictions", "manifest"}
                },
                "road_review_queue": queue_ref,
                "road_review_readiness": route_review_readiness(queue),
                "osm_acquisition": {
                    "acquisition_id": acquisition_id,
                    "requested_way_count": len(acquisition["requested_osm_way_ids"]),
                    "acquired_way_count": len(acquisition["acquired_osm_way_ids"]),
                    "missing_way_ids": acquisition["missing_osm_way_ids"],
                    "restriction_relation_count": acquisition["restriction_relation_count"],
                    "gazette_named_road_names": road_names,
                    "gazette_named_road_candidate_count": len(named_extract.acquisition["candidate_osm_way_ids"]) if named_extract else 0,
                    "gazette_named_road_restriction_relation_count": named_extract.acquisition["restriction_relation_count"] if named_extract else 0,
                    "gazette_named_road_acquisition_id": named_extract.acquisition["acquisition_id"] if named_extract else None,
                    "status": "acquired_not_network_approved",
                },
                "route_approval_status": "not_approved",
            },
            "artifact_refs": [
                {"artifact_id": value["artifact_id"], "version": value["version"]}
                for value in all_refs.values()
            ],
            "run_ids": [run["run_id"]],
            "detail": {
                "stage": "route_scoped_osm_acquired",
                "acquisition_id": acquisition_id,
                "missing_way_ids": acquisition["missing_osm_way_ids"],
                "limitations": [
                    "Provider-selected route ways and exact Gazette-named highway candidates in the bounded terminal extent were acquired separately.",
                    "Gazette-named road candidates may lie outside the provider-selected route and remain unreviewed.",
                    "Missing requested ways are not substituted.",
                    "OSM tags and geometry do not prove legal bus access or operational status.",
                    "Restriction relation coverage may be incomplete; absence is not proof of no restriction.",
                    "The ORS route remains a candidate, not a Gazette-conforming or approved route.",
                ],
            },
        }

    return source_acquisition
