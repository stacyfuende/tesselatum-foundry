"""Trusted reconstruction stage from immutable analyst decisions and OSM sources."""
from __future__ import annotations

import json
import math
from typing import Any

from tessellatum_foundry.api.worker_identity import WorkerJobScope
from tessellatum_foundry.planning.gazette_graph import reconstruct_gazette_route
from tessellatum_foundry.planning.osm_restrictions import normalize_osm_turn_restrictions
from tessellatum_foundry.planning.place_review import place_review_readiness
from tessellatum_foundry.planning.route_review import route_review_readiness

_ROUTE_MEDIA = "application/vnd.tessellatum.spatial-feature-collection+json"
_WGS84 = {"authority": "EPSG", "code": 4326}


class GazetteReconstructionStageError(ValueError):
    """Immutable review or source lineage is not ready for reconstruction."""


def _ref(record: dict[str, Any]) -> dict[str, str]:
    checksum = record.get("checksum")
    if not isinstance(checksum, dict):
        raise GazetteReconstructionStageError("Artifact checksum is missing.")
    reference = {
        "artifact_id": record.get("artifact_id"),
        "version": record.get("version"),
        "checksum": checksum.get("value"),
    }
    if any(not isinstance(value, str) or not value.strip() for value in reference.values()):
        raise GazetteReconstructionStageError("Artifact reference is incomplete.")
    return reference


def _read(foundry: Any, reference: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
    if not isinstance(reference, dict) or not all(
        isinstance(reference.get(key), str) and reference[key].strip()
        for key in ("artifact_id", "version", "checksum")
    ):
        raise GazetteReconstructionStageError("An exact immutable Artifact reference is required.")
    record = foundry.get_artifact(reference["artifact_id"], reference["version"])
    if _ref(record) != {key: reference[key] for key in ("artifact_id", "version", "checksum")}:
        raise GazetteReconstructionStageError("Artifact checksum differs from the checkpoint reference.")
    return record, foundry.read_artifact(record)


def _json(content: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GazetteReconstructionStageError(f"{label} Artifact is not valid UTF-8 JSON.") from error
    if not isinstance(value, dict):
        raise GazetteReconstructionStageError(f"{label} Artifact must contain a JSON object.")
    return value


def _store(
    foundry: Any, scope: WorkerJobScope, *, artifact_id: str,
    content: bytes, role: str, metadata: dict[str, Any],
    rights: dict[str, Any] | None, spatial: dict[str, Any] | None = None,
    media_type: str = "application/json", format_name: str = "foundry-gazette-json",
) -> dict[str, Any]:
    return foundry.store_artifact(
        artifact_id=artifact_id, version="1.0.0", content=content,
        created_by=scope.worker_id, media_type=media_type, format_name=format_name,
        spatial=spatial, rights=rights,
        metadata={"artifact_role": role, **metadata},
    )


def _same_parent(decision: dict[str, Any], original: dict[str, Any], label: str) -> None:
    parent = decision.get("metadata", {}).get("parent_queue_artifact")
    if not isinstance(original, dict) or not isinstance(parent, dict) or any(
        parent.get(key) != original.get(key)
        for key in ("artifact_id", "version", "checksum")
    ):
        raise GazetteReconstructionStageError(
            f"{label} decision is not a snapshot of the exact queued review Artifact."
        )


def _anchor_candidate(entry: dict[str, Any], role: str) -> dict[str, Any]:
    selected_id = entry.get("selected_source_id")
    candidate = next(
        (item for item in entry.get("candidates", []) if item.get("source_id") == selected_id),
        None,
    )
    if not isinstance(candidate, dict) or candidate.get("anchor_approved") is not True:
        raise GazetteReconstructionStageError(
            f"The selected {role} identity requires a separate approve_anchor decision."
        )
    coordinates = candidate.get("coordinates")
    tolerance = candidate.get("max_snap_distance_m")
    if (
        not isinstance(coordinates, list) or len(coordinates) != 2
        or any(
            isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value)
            for value in coordinates
        )
        or not -180 <= coordinates[0] <= 180 or not -90 <= coordinates[1] <= 90
        or isinstance(tolerance, bool) or not isinstance(tolerance, (int, float))
        or not 0 < tolerance <= 1000
    ):
        raise GazetteReconstructionStageError(
            f"Approved {role} anchor has invalid coordinates or snap tolerance."
        )
    return {
        "source_id": selected_id,
        "name": candidate.get("name"),
        "coordinates": coordinates,
        "source_record": candidate.get("source_record") or {},
        "gazetteer_artifact": candidate.get("gazetteer_artifact") or {},
        "max_snap_distance_m": tolerance,
        "review": candidate.get("review") or {},
    }


def create_gazette_reconstruction_handler():
    """Create the reconstruction stage; it performs no external network access."""
    def reconstruction(
        *, foundry: Any, scope: WorkerJobScope, artifacts: Any,
        request: dict[str, Any], checkpoint: dict[str, Any],
    ) -> dict[str, Any]:
        road_queue_record, road_queue_bytes = _read(foundry, checkpoint.get("road_review_decision"))
        road_queue_metadata = road_queue_record.get("metadata", {})
        if (
            road_queue_record.get("media_type") != "application/json"
            or road_queue_metadata.get("artifact_role") != "gazette_route_review_queue"
        ):
            raise GazetteReconstructionStageError("Road decision Artifact has an unexpected role.")
        original_road_queue = checkpoint.get("road_review_queue")
        _same_parent(road_queue_record, original_road_queue, "Road")
        road_queue = _json(road_queue_bytes, "Road review decision")
        readiness = route_review_readiness(road_queue)
        if not readiness["ready_for_network_reconstruction"]:
            raise GazetteReconstructionStageError("Every Gazette road instruction needs an explicit selected source feature.")

        osm_refs = checkpoint.get("osm_artifacts")
        if not isinstance(osm_refs, dict) or not {"roads", "restrictions"}.issubset(osm_refs):
            raise GazetteReconstructionStageError("Checkpoint lacks exact road and restriction source Artifacts.")
        roads_record, roads_bytes = _read(foundry, osm_refs["roads"])
        restrictions_record, restrictions_bytes = _read(foundry, osm_refs["restrictions"])
        roads_metadata = roads_record.get("metadata", {})
        restrictions_metadata = restrictions_record.get("metadata", {})
        if (
            roads_record.get("media_type") != _ROUTE_MEDIA
            or roads_record.get("spatial", {}).get("kind") != "vector"
            or roads_record.get("spatial", {}).get("crs") != _WGS84
            or roads_metadata.get("artifact_role") != "derived_road_network"
        ):
            raise GazetteReconstructionStageError("Road source must be a WGS84 derived_road_network Artifact.")
        if (
            restrictions_record.get("media_type") != "application/json"
            or restrictions_metadata.get("artifact_role") != "turn_restriction_relations"
            or not roads_metadata.get("acquisition_id")
            or restrictions_metadata.get("acquisition_id") != roads_metadata.get("acquisition_id")
        ):
            raise GazetteReconstructionStageError("Road and restriction Artifacts must be the exact pair from one OSM acquisition.")
        for metadata_key, source_record in (
            ("source_roads_artifact", roads_record),
            ("source_restrictions_artifact", restrictions_record),
        ):
            expected = road_queue_metadata.get(metadata_key)
            if expected != _ref(source_record):
                raise GazetteReconstructionStageError(
                    f"Road review queue was created against a different {metadata_key} Artifact."
                )
        roads = _json(roads_bytes, "Road network")
        restrictions_document = _json(restrictions_bytes, "Turn restrictions")
        if roads.get("type") != "FeatureCollection" or not isinstance(roads.get("features"), list):
            raise GazetteReconstructionStageError("Road source is not a GeoJSON FeatureCollection.")
        if restrictions_document.get("type") != "FeatureCollection" or not isinstance(restrictions_document.get("features"), list):
            raise GazetteReconstructionStageError("Turn restriction source is not a FeatureCollection.")
        executable_restrictions, unresolved_restrictions = normalize_osm_turn_restrictions(
            restrictions_document["features"]
        )
        roads["turn_restrictions"] = executable_restrictions
        roads["metadata"] = {
            "source": "OpenStreetMap",
            "acquisition_id": roads_metadata["acquisition_id"],
            "source_restriction_relation_count": len(restrictions_document["features"]),
            "executable_turn_restriction_count": len(executable_restrictions),
            "unresolved_turn_restriction_count": len(unresolved_restrictions),
        }

        route_spec = road_queue.get("route_specification")
        if not isinstance(route_spec, dict) or not isinstance(route_spec.get("direction"), dict):
            raise GazetteReconstructionStageError("Road review queue lacks its preserved Gazette direction specification.")
        direction_name = request["direction"]
        if road_queue.get("route_id") != request["route_id"] or road_queue.get("direction") != direction_name:
            raise GazetteReconstructionStageError("Road review decision belongs to a different route or direction.")
        direction = json.loads(json.dumps(route_spec["direction"]))
        selected_by_id = {
            item["instruction_id"]: item["selected_source_id"]
            for item in road_queue.get("instructions", [])
        }
        for sequence, instruction in enumerate(direction.get("instructions", [])):
            instruction_id = f"{direction_name}-{sequence:04d}"
            instruction["sequence"] = sequence
            if instruction.get("instruction_type") != "road":
                continue
            selected = selected_by_id.get(instruction_id)
            if not selected:
                raise GazetteReconstructionStageError(
                    f"Road instruction {instruction_id} has no analyst-selected source feature."
                )
            instruction["matches"] = [{"feature_id": selected}]
            instruction["resolution_status"] = "matched"

        place_record, place_bytes = _read(foundry, checkpoint.get("place_review_decision"))
        place_metadata = place_record.get("metadata", {})
        if (
            place_record.get("media_type") != "application/json"
            or place_metadata.get("artifact_role") != "gazette_place_review_queue"
        ):
            raise GazetteReconstructionStageError("Place decision Artifact has an unexpected role.")
        _same_parent(place_record, checkpoint.get("place_review_queue"), "Place")
        place_queue = _json(place_bytes, "Place review decision")
        if place_queue.get("workflow") != "gazette-place-identity-review" or place_queue.get("route_id") != request["route_id"]:
            raise GazetteReconstructionStageError("Place review decision belongs to another Gazette route.")
        place_readiness = place_review_readiness(place_queue)
        gazetteer_ref = place_metadata.get("source_gazetteer_artifact")
        if not isinstance(gazetteer_ref, dict):
            raise GazetteReconstructionStageError("Place review Artifact lacks gazetteer source lineage.")
        gazetteer_record, _ = _read(foundry, gazetteer_ref)
        if (
            gazetteer_record.get("media_type") != _ROUTE_MEDIA
            or gazetteer_record.get("spatial", {}).get("kind") != "vector"
            or gazetteer_record.get("metadata", {}).get("artifact_role") != "place_gazetteer"
            or gazetteer_record.get("spatial", {}).get("crs") != _WGS84
            or not all(
                isinstance(gazetteer_record.get("rights", {}).get(key), str)
                and gazetteer_record["rights"][key].strip()
                for key in ("source_uri", "license_id", "attribution")
            )
        ):
            raise GazetteReconstructionStageError("Place review gazetteer lineage, CRS or rights are invalid.")
        if place_queue.get("gazetteer_artifact", {}).get("artifact_id") != gazetteer_ref.get("artifact_id") or place_queue.get("gazetteer_artifact", {}).get("version") != gazetteer_ref.get("version") or place_queue.get("gazetteer_artifact", {}).get("checksum") != gazetteer_ref.get("checksum"):
            raise GazetteReconstructionStageError("Place review queue content and Artifact metadata disagree on gazetteer lineage.")

        entries = place_queue.get("entries", [])
        terminals = {}
        for role in ("origin", "destination"):
            entry = next((item for item in entries if item.get("entry_id") == f"terminal-{role}"), None)
            if not isinstance(entry, dict):
                raise GazetteReconstructionStageError(f"Place review queue lacks a {role} identity entry.")
            terminals[role] = _anchor_candidate(entry, role)
        intermediates = []
        for entry in entries:
            entry_id = entry.get("entry_id", "")
            if entry.get("role") in {"origin", "destination"} or not isinstance(entry_id, str) or not entry_id.startswith(f"{direction_name}-"):
                continue
            approved = [
                candidate for candidate in entry.get("candidates", [])
                if candidate.get("anchor_approved") is True
            ]
            if not approved:
                continue
            selected = entry.get("selected_source_id")
            if len(approved) != 1 or approved[0].get("source_id") != selected:
                raise GazetteReconstructionStageError(
                    f"Intermediate anchor {entry_id} is approved but is not the uniquely selected identity."
                )
            candidate = approved[0]
            sequence = entry.get("sequence")
            coordinates = candidate.get("coordinates")
            tolerance = candidate.get("max_snap_distance_m")
            if (
                isinstance(sequence, bool) or not isinstance(sequence, int)
                or not isinstance(coordinates, list) or len(coordinates) != 2
                or any(
                    isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    for value in coordinates
                )
                or not -180 <= coordinates[0] <= 180 or not -90 <= coordinates[1] <= 90
                or isinstance(tolerance, bool) or not isinstance(tolerance, (int, float))
                or not 0 < tolerance <= 1000
            ):
                raise GazetteReconstructionStageError(f"Intermediate anchor {entry_id} has invalid geometry constraints.")
            intermediates.append({
                "entry_id": entry_id, "sequence": sequence,
                "role": entry.get("role"), "gazette_text": entry.get("gazette_text"),
                "source_id": selected, "name": candidate.get("name"),
                "coordinates": coordinates,
                "source_record": candidate.get("source_record") or {},
                "gazetteer_artifact": candidate.get("gazetteer_artifact") or {},
                "max_snap_distance_m": tolerance,
                "review": candidate.get("review") or {},
            })

        route_metadata = json.loads(json.dumps(route_spec.get("route", {})))
        for field in ("origin_anchor", "destination_anchor", "instruction_anchors"):
            route_metadata.pop(field, None)
        if intermediates:
            direction["instruction_anchors"] = intermediates
        parsed_route = {
            "source": route_spec.get("source", {}),
            "route": route_metadata,
            "directions": [direction],
        }
        parsed_route["route"]["origin_anchor"] = terminals["origin"]
        parsed_route["route"]["destination_anchor"] = terminals["destination"]
        result = reconstruct_gazette_route(parsed_route, roads)
        place_lineage = {
            "artifact_id": place_record["artifact_id"],
            "version": place_record["version"],
            "checksum": place_record["checksum"]["value"],
            "gazetteer_artifact": _ref(gazetteer_record),
            "approved_terminal_anchors": terminals,
            "approved_intermediate_anchors": intermediates,
            "constraint_scope": (
                "origin_destination_and_ordered_intermediate_instructions"
                if intermediates else "origin_and_destination_only"
            ),
        }
        result["place_anchor_constraints"] = place_lineage
        result["review_readiness"] = readiness
        result["review_queue_lineage"] = {
            "artifact_id": road_queue_record["artifact_id"],
            "version": road_queue_record["version"],
            "checksum": road_queue_record["checksum"]["value"],
            "review_revision": road_queue_metadata.get("review_revision", 0),
            "parent_queue_artifact": road_queue_metadata.get("parent_queue_artifact"),
        }
        result["network_source_lineage"] = {
            "acquisition_id": roads_metadata["acquisition_id"],
            "roads": _ref(roads_record),
            "restrictions": _ref(restrictions_record),
            "licence": roads_record.get("rights", {}).get("license_id"),
            "attribution": roads_record.get("rights", {}).get("attribution"),
        }
        resolved_places = {item["entry_id"] for item in intermediates}
        unresolved_non_road = [
            item for item in readiness["unresolved_non_road_instruction_ids"]
            if item not in resolved_places
        ]
        result["review_readiness"] = {
            **readiness,
            "resolved_non_road_instruction_ids": sorted(resolved_places),
            "unresolved_non_road_instruction_ids": unresolved_non_road,
            "ready_for_complete_route": not readiness["unresolved_instruction_ids"] and not unresolved_non_road,
        }
        result["place_review_readiness"] = place_readiness
        result["completeness_status"] = (
            "road_candidate_only_non_road_instructions_unresolved"
            if unresolved_non_road else "all_instruction_types_resolved_before_network_validation"
        )

        # Keep the source's complete instruction ledger beside the geometry so
        # downstream review tools do not have to reconstruct missing context
        # from a report. This is descriptive provenance, never route geometry.
        unresolved_ids = set(unresolved_non_road)
        non_road_records = {
            item.get("instruction_id"): item
            for item in road_queue.get("non_road_instructions", [])
            if isinstance(item, dict) and isinstance(item.get("instruction_id"), str)
        }
        place_entries_by_id = {
            item.get("entry_id"): item
            for item in entries
            if isinstance(item, dict) and isinstance(item.get("entry_id"), str)
        }
        instruction_ledger = []
        for sequence, instruction in enumerate(direction.get("instructions", [])):
            instruction_id = f"{direction_name}-{sequence:04d}"
            instruction_type = instruction.get("instruction_type")
            is_unresolved = instruction_id in unresolved_ids
            source_text = instruction.get("source_text")
            resolution = non_road_records.get(instruction_id) if is_unresolved else None
            if not is_unresolved and instruction_type == "road":
                selected_feature_id = selected_by_id.get(instruction_id)
                if selected_feature_id:
                    resolution = {
                        "source_feature_id": selected_feature_id,
                        "source": "openstreetmap",
                        "selection_status": "analyst_selected",
                    }
            elif not is_unresolved:
                place_entry = place_entries_by_id.get(instruction_id)
                selected_source_id = place_entry.get("selected_source_id") if place_entry else None
                selected_candidates = [
                    candidate for candidate in (place_entry or {}).get("candidates", [])
                    if candidate.get("source_id") == selected_source_id
                    and candidate.get("anchor_approved") is True
                ]
                if selected_source_id and len(selected_candidates) == 1:
                    candidate = selected_candidates[0]
                    resolution = {
                        "source_id": selected_source_id,
                        "label": candidate.get("name"),
                        "coordinates": candidate.get("coordinates"),
                        "source_record": candidate.get("source_record") or {},
                        "gazetteer_artifact": candidate.get("gazetteer_artifact") or {},
                        "max_snap_distance_m": candidate.get("max_snap_distance_m"),
                        "review": candidate.get("review") or {},
                        "selection_status": "analyst_approved_anchor",
                    }
            instruction_ledger.append({
                "instruction_id": instruction_id,
                "sequence": sequence,
                "instruction_type": instruction_type,
                "source_text": source_text,
                "normalized_text": instruction.get("normalized_text"),
                "status": "unresolved" if is_unresolved else (
                    "road_feature_selected" if instruction_type == "road"
                    else "place_anchor_approved"
                ),
                "resolution": resolution,
            })
        candidate_document = result.get("candidate_geometry")
        if not isinstance(candidate_document, dict) or candidate_document.get("type") != "FeatureCollection":
            raise GazetteReconstructionStageError("Reconstruction did not produce a GeoJSON FeatureCollection.")
        candidate_document["metadata"] = {
            **(candidate_document.get("metadata") or {}),
            "gazette_source_instruction_ledger": instruction_ledger,
            "gazette_place_anchor_lineage": place_lineage,
            "unresolved_source_instruction_ids": sorted(unresolved_ids),
            "completeness_status": result["completeness_status"],
            "route_approval_status": "not_approved",
            "note": "Instruction ledger is source provenance; unresolved instructions are not represented as inferred geometry.",
        }
        result["review_requirements"] = list(result.get("review_requirements", [])) + [
            "Analyst-selected road features constrain this candidate; they do not prove legal bus access or Gazette conformity.",
            "Unresolved landmarks, junctions or termini are retained as explicit completeness gaps.",
            "Candidate geometry requires independent continuity, direction, restriction and access validation; route approval remains separate.",
            "The supplied review Artifacts are immutable snapshots; the trusted application must ensure they are current before submission.",
        ]
        candidate_bytes = json.dumps(
            result["candidate_geometry"], ensure_ascii=False, allow_nan=False,
            sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        candidate_record = _store(
            foundry, scope, artifact_id=f"gazette-job-{scope.job_id}-{direction_name}-candidate",
            content=candidate_bytes, role="gazette_route_candidate_geometry",
            metadata={
                "route_id": request["route_id"], "direction": direction_name,
                "review_queue_artifact": result["review_queue_lineage"],
                "place_anchor_constraints": place_lineage,
                "roads_artifact": result["network_source_lineage"]["roads"],
                "restrictions_artifact": result["network_source_lineage"]["restrictions"],
                "candidate_status": result["status"],
                "geometry_is_operationally_verified": False,
                "route_approval_status": "not_approved",
            },
            rights=roads_record.get("rights"),
            spatial={"kind": "vector", "crs": _WGS84, "geometry_types": ["LineString"]},
            media_type=_ROUTE_MEDIA,
            format_name="Foundry Gazette Candidate Geometry FeatureCollection",
        )
        candidate_ref = _ref(candidate_record)
        result["candidate_geometry_artifact"] = candidate_record
        report_document = json.loads(json.dumps(result))
        report_document.pop("candidate_geometry", None)
        report_document["candidate_geometry_artifact"] = candidate_ref
        report_document["route_id"] = request["route_id"]
        report_document["direction"] = direction_name
        report_document["report_type"] = "gazette_route_reconstruction"
        report_document["report_version"] = "1.0.0"
        report_document["route_approval_status"] = "not_approved"
        for direction_result in report_document.get("directions", []):
            # Keep the explicit null for blocked directions in the report;
            # successful geometry remains in the dedicated candidate Artifact.
            direction_result["geometry"] = None
        report_record = _store(
            foundry, scope,
            artifact_id=f"gazette-job-{scope.job_id}-{direction_name}-reconstruction-report",
            content=json.dumps(
                report_document, ensure_ascii=False, allow_nan=False,
                sort_keys=True, separators=(",", ":"),
            ).encode("utf-8"),
            role="gazette_route_reconstruction_report",
            metadata={
                "route_id": request["route_id"], "direction": direction_name,
                "candidate_artifact": candidate_ref,
                "review_queue_artifact": result["review_queue_lineage"],
                "roads_artifact": result["network_source_lineage"]["roads"],
                "restrictions_artifact": result["network_source_lineage"]["restrictions"],
                "place_anchor_constraints": place_lineage,
                "report_status": result["status"],
                "route_approval_status": "not_approved",
            },
            rights=roads_record.get("rights"),
            format_name="Foundry Gazette Route Reconstruction Report JSON",
        )
        return {
            "outcome": "continue",
            "checkpoint_updates": {
                "candidate_artifact": candidate_ref,
                "reconstruction_report_artifact": _ref(report_record),
                "route_approval_status": "not_approved",
                "candidate_status": result["status"],
            },
            "artifact_refs": [
                {"artifact_id": candidate_record["artifact_id"], "version": candidate_record["version"]},
                {"artifact_id": report_record["artifact_id"], "version": report_record["version"]},
            ],
            "detail": {
                "stage": "candidate_reconstructed",
                "candidate_status": result["status"],
                "direction": direction_name,
                "unresolved_non_road_instruction_ids": unresolved_non_road,
                "route_approval_status": "not_approved",
                "unresolved_turn_restriction_count": len(unresolved_restrictions),
            },
        }

    return reconstruction
