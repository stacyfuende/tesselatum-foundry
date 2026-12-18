"""Durable, route-scoped acquisition of OSM place candidates for Gazette review."""
from __future__ import annotations

import json
import math
from typing import Any
from urllib.parse import quote

from tessellatum_foundry.planning.gazette_route import resolve_place_references
from tessellatum_foundry.sources.openstreetmap import (
    BoundingBox,
    acquire_named_place_candidates,
)
from tessellatum_foundry.sources.nominatim import (
    DEFAULT_NOMINATIM_ENDPOINT,
    discover_named_places,
)

_ROUTE_MEDIA = "application/vnd.tessellatum.spatial-feature-collection+json"
_WGS84 = {"authority": "EPSG", "code": 4326}


def _canonical_json(value: dict[str, Any]) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _reference(record: dict[str, Any]) -> dict[str, str]:
    checksum = record.get("checksum")
    if not isinstance(checksum, dict):
        raise ValueError("Artifact checksum is missing.")
    reference = {
        "artifact_id": record.get("artifact_id"),
        "version": record.get("version"),
        "checksum": checksum.get("value"),
    }
    if any(not isinstance(value, str) or not value.strip() for value in reference.values()):
        raise ValueError("Artifact reference is incomplete.")
    return reference


def _store(
    foundry: Any,
    *,
    artifact_id: str,
    content: bytes,
    created_by: str,
    media_type: str,
    format_name: str,
    role: str,
    job_id: str,
    route_id: str,
    direction: str,
    acquisition_id: str,
    rights: dict[str, Any],
    spatial: dict[str, Any] | None = None,
    extra_metadata: dict[str, Any] | None = None,
    parent_refs: list[dict[str, str]] | None = None,
) -> dict[str, str]:
    record = foundry.store_artifact(
        artifact_id=artifact_id,
        version="1.0.0",
        content=content,
        created_by=created_by,
        media_type=media_type,
        format_name=format_name,
        spatial=spatial,
        rights=rights,
        parent_refs=parent_refs or [],
        metadata={
            "artifact_role": role,
            "job_id": job_id,
            "route_id": route_id,
            "direction": direction,
            "acquisition_id": acquisition_id,
            **(extra_metadata or {}),
        },
    )
    return _reference(record)


def _place_names(parsed_route: dict[str, Any]) -> list[str]:
    route = parsed_route.get("route", {})
    names = []
    for field in ("origin", "destination"):
        value = route.get(field)
        if isinstance(value, str) and value.strip():
            names.append(value.strip())
    for direction in parsed_route.get("directions", []):
        for instruction in direction.get("instructions", []):
            if instruction.get("instruction_type") in {"terminal", "junction", "landmark"}:
                value = instruction.get("source_text")
                if isinstance(value, str) and value.strip():
                    names.append(value.strip())
    unique = []
    seen = set()
    for value in names:
        key = " ".join(value.casefold().split())
        if key not in seen:
            unique.append(value)
            seen.add(key)
    if not unique:
        raise ValueError("Parsed Gazette route contains no named place references.")
    if len(unique) > 30:
        raise ValueError("Gazette route contains more than 30 named place references; split the source into smaller route sections.")
    return unique


def _stops_bbox(stops: dict[str, Any]) -> BoundingBox:
    if not isinstance(stops, dict) or stops.get("type") != "FeatureCollection":
        raise ValueError("Route stop Artifact is not a FeatureCollection.")
    features = stops.get("features")
    if not isinstance(features, list) or not 2 <= len(features) <= 50:
        raise ValueError("Route stop Artifact must contain 2–50 ordered points.")
    coordinates = []
    for index, feature in enumerate(features):
        geometry = feature.get("geometry") if isinstance(feature, dict) else None
        point = geometry.get("coordinates") if isinstance(geometry, dict) else None
        if (
            not isinstance(geometry, dict) or geometry.get("type") != "Point"
            or not isinstance(point, list) or len(point) != 2
            or any(isinstance(value, bool) or not isinstance(value, (int, float))
                   or not math.isfinite(value) for value in point)
            or not -180 <= point[0] <= 180 or not -90 <= point[1] <= 90
        ):
            raise ValueError(f"Route stop {index} is not a finite WGS84 Point.")
        coordinates.append((float(point[0]), float(point[1])))
    # A modest margin makes exact-name place lookups resilient to small stop
    # placement differences without turning this into a city-wide extract.
    margin = 0.02
    west = max(-180.0, min(item[0] for item in coordinates) - margin)
    east = min(180.0, max(item[0] for item in coordinates) + margin)
    south = max(-90.0, min(item[1] for item in coordinates) - margin)
    north = min(90.0, max(item[1] for item in coordinates) + margin)
    return BoundingBox(west=west, south=south, east=east, north=north)


def create_gazette_place_acquisition_handler(
    *,
    overpass_transport=None,
    overpass_endpoint: str = "https://overpass-api.de/api/interpreter",
    overpass_timeout: float = 30.0,
    geocoder_transport=None,
    nominatim_endpoint: str = DEFAULT_NOMINATIM_ENDPOINT,
    geocoder_sleep=None,
):
    """Discover place candidates from route text before requiring spatial inputs."""
    def handle(*, foundry, scope, artifacts, request, checkpoint):
        parsed = checkpoint.get("parsed_route")
        if not isinstance(parsed, dict):
            raise ValueError("Parsed Gazette direction is missing before place acquisition.")
        parsed_reference = checkpoint.get("parsed_route_artifact")
        if not isinstance(parsed_reference, dict):
            raise ValueError("Parsed route Artifact is missing before place acquisition.")
        parsed_record = foundry.get_artifact(
            parsed_reference.get("artifact_id", ""), parsed_reference.get("version", "")
        )
        if (
            parsed_record.get("checksum", {}).get("value") != parsed_reference.get("checksum")
            or parsed_record.get("metadata", {}).get("artifact_role") != "gazette_parsed_route_direction"
        ):
            raise ValueError("Parsed route Artifact checksum or role is invalid.")
        parsed_metadata = parsed_record.get("metadata", {})
        if (
            parsed_metadata.get("job_id") != scope.job_id
            or parsed_metadata.get("route_id") != request.get("route_id")
            or parsed_metadata.get("direction") != request.get("direction")
        ):
            raise ValueError("Parsed route Artifact belongs to a different Job or direction.")
        parsed_document = json.loads(foundry.read_artifact(parsed_record).decode("utf-8"))
        if (
            parsed_document.get("parsed_route") != parsed
            or parsed_document.get("route_id") != request.get("route_id")
            or parsed_document.get("direction") != request.get("direction")
        ):
            raise ValueError("Parsed route checkpoint does not match its immutable Artifact.")
        names = _place_names(parsed)
        route = parsed.get("route", {})
        terminal_names = [route.get("origin"), route.get("destination")]
        if any(not isinstance(name, str) or not name.strip() for name in terminal_names):
            raise ValueError("Both named route terminals are required for source-first place discovery.")
        source = request.get("source", {})
        publication = source.get("publication", "") if isinstance(source, dict) else ""
        country_code = (
            source.get("country_code") if isinstance(source, dict) else None
        ) or request.get("country_code")
        if not country_code and isinstance(publication, str) and "kenya gazette" in publication.casefold():
            country_code = "ke"

        geocoder_options = {
            "country_codes": country_code,
            "endpoint": nominatim_endpoint,
            "transport": geocoder_transport,
        }
        if geocoder_sleep is not None:
            geocoder_options["sleep"] = geocoder_sleep
        # Geocode only the two terminals. Intermediate road/place instructions
        # are searched together in one route-bounded Overpass request below;
        # this avoids turning Gazette parsing into bulk geocoding.
        discovery = discover_named_places(terminal_names, **geocoder_options)
        geocoded_features = discovery.feature_collection["features"]
        primary_by_name = {}
        for feature in geocoded_features:
            properties = feature.get("properties", {})
            name = properties.get("name") if isinstance(properties, dict) else None
            if name and properties.get("source_rank") == 1:
                primary_by_name.setdefault(" ".join(name.casefold().split()), feature)

        stops_reference = checkpoint.get("stops_artifact")
        user_supplied_stops = isinstance(stops_reference, dict)
        if user_supplied_stops:
            stops_record = foundry.get_artifact(
                stops_reference.get("artifact_id", ""), stops_reference.get("version", "")
            )
            canonical_checksum = stops_record.get("checksum", {}).get("value")
            if canonical_checksum != stops_reference.get("checksum"):
                raise ValueError("Route stop Artifact checksum does not match its checkpoint reference.")
            spatial = stops_record.get("spatial", {})
            stop_metadata = stops_record.get("metadata", {})
            geometry_types = spatial.get("geometry_types", []) if isinstance(spatial, dict) else []
            if (
                not isinstance(spatial, dict)
                or stop_metadata.get("artifact_role") != "gazette_route_stops"
                or stop_metadata.get("job_id") != scope.job_id
                or stop_metadata.get("route_id") != request.get("route_id")
                or stop_metadata.get("direction") != request.get("direction")
                or spatial.get("crs") != _WGS84
                or not isinstance(geometry_types, list)
                or "Point" not in geometry_types
            ):
                raise ValueError("Route stop Artifact must declare WGS84 Point geometry.")
            stops = json.loads(foundry.read_artifact(stops_record).decode("utf-8"))
        else:
            missing_terminals = [
                name for name in terminal_names
                if not isinstance(name, str)
                or " ".join(name.casefold().split()) not in primary_by_name
            ]
            if missing_terminals:
                raise ValueError(
                    "Could not independently locate both route terminals: "
                    + ", ".join(str(item) for item in missing_terminals)
                    + ". Refine the source text or add a geographic context; coordinates are not required."
                )
            terminal_features = []
            for index, name in enumerate(terminal_names):
                feature = primary_by_name[" ".join(name.casefold().split())]
                terminal_features.append({
                    "type": "Feature",
                    "id": f"discovered-stop-{index + 1}",
                    "geometry": feature["geometry"],
                    "properties": {
                        "name": name,
                        "candidate_source": feature["properties"]["source_uri"],
                        "candidate_status": "provisional_unreviewed",
                        "source_rank": feature["properties"]["source_rank"],
                    },
                })
            if len(terminal_features) != 2:
                raise ValueError("Place discovery must produce exactly two provisional route terminals.")
            stops = {
                "type": "FeatureCollection",
                "name": "provisional_gazette_route_stops",
                "features": terminal_features,
            }
        bbox = _stops_bbox(stops)
        extract = acquire_named_place_candidates(
            names,
            bbox,
            endpoint=overpass_endpoint,
            timeout=overpass_timeout,
            transport=overpass_transport,
        )
        # Preserve Nominatim matches alongside exact-name Overpass features.
        feature_collection = extract["feature_collection"]
        osm_candidate_count = len(feature_collection["features"])
        feature_collection["features"].extend(geocoded_features)
        acquisition = extract["acquisition"]
        acquisition_id = acquisition["acquisition_id"]

        # Gazette-named junctions and landmarks are route-waypoint candidates,
        # not just annotations. Insert only a uniquely named OSM point in the
        # source's stated order; ambiguity remains in the gazetteer for review.
        if not user_supplied_stops:
            intermediate_features = []
            seen_intermediates = set()
            for direction in parsed.get("directions", []):
                if direction.get("direction") != request.get("direction"):
                    continue
                for instruction in direction.get("instructions", []):
                    if instruction.get("instruction_type") not in {"junction", "landmark"}:
                        continue
                    name = instruction.get("source_text")
                    if not isinstance(name, str) or not name.strip():
                        continue
                    key = " ".join(name.casefold().split())
                    if key in seen_intermediates:
                        continue
                    seen_intermediates.add(key)
                    matches = {}
                    for candidate in feature_collection.get("features", []):
                        properties = candidate.get("properties", {})
                        geometry = candidate.get("geometry", {})
                        candidate_name = properties.get("name") if isinstance(properties, dict) else None
                        if (
                            isinstance(candidate_name, str)
                            and " ".join(candidate_name.casefold().split()) == key
                            and isinstance(geometry, dict)
                            and geometry.get("type") == "Point"
                        ):
                            matches.setdefault(str(candidate.get("id")), candidate)
                    if len(matches) != 1:
                        continue
                    candidate = next(iter(matches.values()))
                    properties = candidate.get("properties", {})
                    intermediate_features.append({
                        "type": "Feature",
                        "id": f"discovered-waypoint-{len(intermediate_features) + 1}",
                        "geometry": candidate["geometry"],
                        "properties": {
                            "name": name.strip(),
                            "candidate_source": properties.get("source_uri"),
                            "candidate_source_id": candidate.get("id"),
                            "candidate_status": "provisional_unreviewed",
                            "candidate_role": instruction.get("instruction_type"),
                        },
                    })
            ordered_features = [
                terminal_features[0] if not user_supplied_stops else None,
                *intermediate_features,
                terminal_features[1] if not user_supplied_stops else None,
            ] if not user_supplied_stops else stops.get("features", [])
            if not user_supplied_stops:
                ordered_features = [feature for feature in ordered_features if feature is not None]
                for sequence, feature in enumerate(ordered_features):
                    feature["properties"]["sequence"] = sequence
                stops["features"] = ordered_features

            if not user_supplied_stops:
                if not 2 <= len(stops["features"]) <= 50:
                    raise ValueError("Place discovery produced an invalid number of provisional route points.")
                stops_record = foundry.store_artifact(
                    artifact_id=f"gazette-job-{scope.job_id}-discovered-stops",
                    version="1.0.0",
                    content=_canonical_json(stops),
                    created_by=scope.worker_id,
                    media_type=_ROUTE_MEDIA,
                    format_name="Foundry provisional Gazette route stops",
                    spatial={"kind": "vector", "crs": _WGS84, "geometry_types": ["Point"]},
                    rights={
                        "license_id": "ODbL-1.0",
                        "attribution": "© OpenStreetMap contributors",
                        "source_uri": "https://www.openstreetmap.org/copyright",
                    },
                    metadata={
                        "artifact_role": "gazette_route_stops",
                        "job_id": scope.job_id,
                        "route_id": request["route_id"],
                        "direction": request["direction"],
                        "candidate_status": "provisional_unreviewed",
                        "discovery_provider": "Nominatim+Overpass",
                    },
                    parent_refs=[],
                )
                stops_reference = _reference(stops_record)
        osm_rights = {
            "license_id": "ODbL-1.0",
            "attribution": acquisition["attribution"],
            "source_uri": acquisition["attribution_url"],
            "restrictions": [
                "Preserve ODbL attribution and assess share-alike obligations for derived databases."
            ],
        }
        # Named RouteTool stops are retained as explicitly user-supplied
        # candidates, never silently treated as authoritative OSM features.
        for stop_index, stop in enumerate(stops["features"]) if user_supplied_stops else []:
            properties = stop.get("properties", {})
            if not isinstance(properties, dict):
                continue
            stop_id = stop.get("id", f"stop-{stop_index + 1}")
            stop_id = str(stop_id).strip()
            if not stop_id:
                stop_id = f"stop-{stop_index + 1}"
            name = next(
                (properties.get(key).strip() for key in ("name", "stop_name", "label")
                 if isinstance(properties.get(key), str) and properties[key].strip()),
                None,
            )
            if not name:
                continue
            feature_collection["features"].append({
                "type": "Feature",
                "id": f"route-stop/{stop_id}",
                "geometry": stop["geometry"],
                "properties": {
                    "name": name,
                    "source": "RouteTool user-supplied route stop",
                    "source_uri": (
                        "urn:tessellatum:route-stop:"
                        + quote(scope.job_id, safe="")
                        + ":"
                        + quote(stop_id, safe="")
                    ),
                    "source_version": (
                        f"{stops_reference['artifact_id']}@{stops_reference['version']}:"
                        f"{stops_reference['checksum']}"
                    ),
                    "licence": "user-supplied",
                    "attribution": "User-supplied RouteTool stop coordinates",
                    "feature_type": "user_supplied_route_stop",
                },
            })
        place_rights = osm_rights if osm_candidate_count or geocoded_features else {
            "source_uri": f"urn:tessellatum:route-stops:{scope.job_id}",
            "license_id": "user-supplied",
            "attribution": "User-supplied RouteTool stop coordinates",
        }
        base = f"gazette-job-{scope.job_id}-places-{acquisition_id}"
        combined_raw = _canonical_json({
            "nominatim": json.loads(discovery.raw_response.decode("utf-8")),
            "overpass": json.loads(extract["raw_response"].decode("utf-8")),
        })
        raw_ref = _store(
            foundry,
            artifact_id=f"{base}-raw",
            content=combined_raw,
            created_by=scope.worker_id,
            media_type="application/json",
            format_name="foundry-place-discovery-source-bundle",
            role="raw_place_source_response",
            job_id=scope.job_id,
            route_id=request["route_id"],
            direction=request["direction"],
            acquisition_id=acquisition_id,
            rights=osm_rights,
        )
        manifest = {
            **acquisition,
            "artifact_refs": [raw_ref],
            "nominatim_acquisition": discovery.acquisition,
            "overpass_acquisition": acquisition,
            "route_stop_artifact_ref": stops_reference,
        }
        manifest_ref = _store(
            foundry,
            artifact_id=f"{base}-manifest",
            content=_canonical_json(manifest),
            created_by=scope.worker_id,
            media_type="application/json",
            format_name="foundry-osm-place-acquisition-manifest",
            role="place_acquisition_manifest",
            job_id=scope.job_id,
            route_id=request["route_id"],
            direction=request["direction"],
            acquisition_id=acquisition_id,
            rights=osm_rights,
            extra_metadata={"raw_artifact_ref": raw_ref},
            parent_refs=[raw_ref],
        )
        gazetteer_ref = _store(
            foundry,
            artifact_id=f"{base}-gazetteer",
            content=_canonical_json(feature_collection),
            created_by=scope.worker_id,
            media_type=_ROUTE_MEDIA,
            format_name="Foundry Gazette Place Gazetteer FeatureCollection",
            role="place_gazetteer",
            job_id=scope.job_id,
            route_id=request["route_id"],
            direction=request["direction"],
            acquisition_id=acquisition_id,
            rights=place_rights,
            spatial={"kind": "vector", "crs": _WGS84, "geometry_types": ["Point"]},
            extra_metadata={
                "source_timestamp": acquisition.get("source_timestamp"),
                "requested_place_names": names,
                "candidate_feature_count": len(feature_collection["features"]),
                "osm_candidate_feature_count": osm_candidate_count,
                "nominatim_candidate_feature_count": len(geocoded_features),
                "provisional_route_stop_count": len(stops.get("features", [])),
                "raw_artifact_ref": raw_ref,
                "manifest_artifact_ref": manifest_ref,
                "route_stop_artifact_ref": stops_reference,
            },
            parent_refs=[raw_ref, manifest_ref, stops_reference],
        )
        resolved = resolve_place_references(parsed, feature_collection)
        parsed_ref = _store(
            foundry,
            artifact_id=f"gazette-job-{scope.job_id}-parsed-with-place-candidates",
            content=_canonical_json(resolved),
            created_by=scope.worker_id,
            media_type="application/json",
            format_name="foundry-gazette-parsed-route-with-place-candidates",
            role="gazette_parsed_route_with_place_candidates",
            job_id=scope.job_id,
            route_id=request["route_id"],
            direction=request["direction"],
            acquisition_id=acquisition_id,
            rights=None,
            extra_metadata={
                "parent_parsed_route_artifact": checkpoint.get("parsed_route_artifact"),
                "gazetteer_artifact_ref": gazetteer_ref,
            },
            parent_refs=[
                parsed_reference,
                gazetteer_ref,
            ],
        )
        unresolved = []
        route = resolved.get("route", {})
        for role in ("origin", "destination"):
            resolution = route.get("place_resolution", {}).get(role, {})
            if not resolution.get("matches"):
                unresolved.append(resolution.get("query"))
        for direction in resolved.get("directions", []):
            for instruction in direction.get("instructions", []):
                if (
                    instruction.get("instruction_type") in {"terminal", "junction", "landmark"}
                    and instruction.get("place_resolution_status") in {"ambiguous", "unresolved"}
                ):
                    unresolved.append(instruction.get("source_text"))
        return {
            "outcome": "continue",
            "checkpoint_updates": {
                "parsed_route": resolved,
                "parsed_route_artifact": parsed_ref,
                "stops_artifact": stops_reference,
                "gazetteer_artifact": {
                    **gazetteer_ref,
                    "artifact_role": "place_gazetteer",
                    "crs": _WGS84,
                },
                "place_gazetteer_acquisition": {
                    "acquisition_id": acquisition_id,
                    "requested_place_names": names,
                    "candidate_feature_count": len(feature_collection["features"]),
                    "unresolved_place_names": [item for item in unresolved if isinstance(item, str)],
                    "area_of_interest_wgs84": acquisition["area_of_interest_wgs84"],
                    "nominatim_acquisition_id": discovery.acquisition["acquisition_id"],
                    "provisional_route_stop_count": len(stops.get("features", [])),
                    "status": "acquired_for_human_review",
                },
            },
            "artifact_refs": [
                {"artifact_id": item["artifact_id"], "version": item["version"]}
                for item in (raw_ref, manifest_ref, gazetteer_ref, parsed_ref, stops_reference)
            ],
            "detail": {
                "stage": "route_scoped_place_candidates_acquired",
                "candidate_feature_count": len(feature_collection["features"]),
                "unresolved_place_names": [item for item in unresolved if isinstance(item, str)],
                "route_approval_status": "not_approved",
            },
        }

    return handle
