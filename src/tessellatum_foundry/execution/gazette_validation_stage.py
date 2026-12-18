"""Independent source, anchor and directed-graph validation stage."""
from __future__ import annotations

import json
from typing import Any

from tessellatum_foundry.api.worker_identity import WorkerJobScope
from tessellatum_foundry.planning.gazette_validation import (
    build_place_anchor_graph_input,
    build_required_place_anchor_sequence,
    validate_gazette_candidate,
    validate_gazette_route_graph,
)
from tessellatum_foundry.planning.osm_restrictions import normalize_osm_turn_restrictions

_ROUTE_MEDIA = "application/vnd.tessellatum.spatial-feature-collection+json"
_WGS84 = {"authority": "EPSG", "code": 4326}


class GazetteValidationStageError(ValueError):
    """Candidate or immutable validation source lineage is invalid."""


def _ref(record: dict[str, Any]) -> dict[str, str]:
    checksum = record.get("checksum")
    if not isinstance(checksum, dict):
        raise GazetteValidationStageError("Artifact checksum is missing.")
    reference = {
        "artifact_id": record.get("artifact_id"),
        "version": record.get("version"),
        "checksum": checksum.get("value"),
    }
    if any(not isinstance(value, str) or not value.strip() for value in reference.values()):
        raise GazetteValidationStageError("Artifact reference is incomplete.")
    return reference


def _read(foundry: Any, reference: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
    if not isinstance(reference, dict) or not all(
        isinstance(reference.get(key), str) and reference[key].strip()
        for key in ("artifact_id", "version", "checksum")
    ):
        raise GazetteValidationStageError("An exact immutable Artifact reference is required.")
    record = foundry.get_artifact(reference["artifact_id"], reference["version"])
    if _ref(record) != {key: reference[key] for key in ("artifact_id", "version", "checksum")}:
        raise GazetteValidationStageError("Artifact checksum differs from its canonical reference.")
    return record, foundry.read_artifact(record)


def _document(content: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GazetteValidationStageError(f"{label} Artifact is not valid UTF-8 JSON.") from error
    if not isinstance(value, dict):
        raise GazetteValidationStageError(f"{label} Artifact must contain a JSON object.")
    return value


def create_gazette_validation_handler():
    """Create a deterministic validator that uses only exact immutable Artifacts."""
    def validation(
        *, foundry: Any, scope: WorkerJobScope, artifacts: Any,
        request: dict[str, Any], checkpoint: dict[str, Any],
    ) -> dict[str, Any]:
        candidate_record, candidate_bytes = _read(foundry, checkpoint.get("candidate_artifact"))
        candidate_metadata = candidate_record.get("metadata", {})
        if (
            candidate_record.get("media_type") != _ROUTE_MEDIA
            or candidate_metadata.get("artifact_role") != "gazette_route_candidate_geometry"
            or candidate_record.get("spatial", {}).get("crs") != _WGS84
        ):
            raise GazetteValidationStageError("Candidate Artifact is not WGS84 Gazette candidate geometry.")
        candidate = _document(candidate_bytes, "Candidate geometry")
        roads_reference = candidate_metadata.get("roads_artifact")
        roads_record, roads_bytes = _read(foundry, roads_reference)
        roads_metadata = roads_record.get("metadata", {})
        if (
            roads_record.get("media_type") != _ROUTE_MEDIA
            or roads_record.get("spatial", {}).get("crs") != _WGS84
            or roads_metadata.get("artifact_role") != "derived_road_network"
        ):
            raise GazetteValidationStageError("Candidate roads lineage is not a WGS84 derived_road_network Artifact.")
        roads = _document(roads_bytes, "Road network")

        restrictions_reference = candidate_metadata.get("restrictions_artifact")
        restrictions_record, restrictions_bytes = _read(foundry, restrictions_reference)
        restrictions_metadata = restrictions_record.get("metadata", {})
        acquisition_id = roads_metadata.get("acquisition_id")
        if (
            restrictions_record.get("media_type") != "application/json"
            or restrictions_metadata.get("artifact_role") != "turn_restriction_relations"
            or not acquisition_id
            or restrictions_metadata.get("acquisition_id") != acquisition_id
        ):
            raise GazetteValidationStageError("Candidate roads and restrictions are not the exact pair from one OSM acquisition.")
        restriction_document = _document(restrictions_bytes, "Turn restriction")
        if restriction_document.get("type") != "FeatureCollection" or not isinstance(restriction_document.get("features"), list):
            raise GazetteValidationStageError("Turn restriction Artifact is not a relation FeatureCollection.")

        place_constraints = candidate_metadata.get("place_anchor_constraints")
        direction = candidate_metadata.get("direction")
        required_anchors = (
            build_required_place_anchor_sequence(place_constraints, direction)
            if place_constraints is not None else None
        )
        report = validate_gazette_candidate(
            candidate, roads, required_place_anchors=required_anchors,
        )
        normalized, unresolved = normalize_osm_turn_restrictions(restriction_document["features"])
        anchor_input = (
            build_place_anchor_graph_input(place_constraints, direction)
            if place_constraints is not None else {}
        )
        graph_report = validate_gazette_route_graph(
            candidate, roads, normalized, anchor_input=anchor_input, direction=direction,
        )
        report["graph_path_validation"] = graph_report
        report["turn_restriction_source_diagnostics"] = {
            "source_relation_count": len(restriction_document["features"]),
            "executable_restriction_count": len(normalized),
            "unresolved_source_relation_count": len(unresolved),
            "unresolved_relations": unresolved,
            "acquisition_id": acquisition_id,
        }
        report.setdefault("checks", {}).update({
            "directed_network_path_valid": graph_report["passed"],
            "turn_restrictions_respected": graph_report["checks"]["turn_restrictions_respected"],
            "bus_access_allowed": graph_report["checks"]["bus_access_allowed"],
            "derived_edge_sequence_contiguous": graph_report["checks"]["edge_sequence_is_contiguous"],
            "candidate_geometry_matches_derived_edges": graph_report["checks"]["candidate_geometry_matches_derived_edges"],
        })
        report.setdefault("issues", []).extend(graph_report["issues"])
        report["review_requirements"] = list(report.get("review_requirements", [])) + graph_report["review_requirements"]
        report.setdefault("limitations", []).extend([
            "Directed-edge validation replays only supported via-node restriction relations present in the paired source Artifact.",
            "Unknown one-way or bus-access metadata and incomplete restriction relations require human review; they are not proof of permission or absence of restrictions.",
        ])
        if unresolved:
            report["review_requirements"].append(
                "Some source turn-restriction relations are incomplete or unsupported and require manual review."
            )
        if not restriction_document["features"]:
            report["review_requirements"].append(
                "No turn-restriction relations were present in this extract; absence is not evidence that no restriction exists."
            )
        candidate_status = candidate_metadata.get("candidate_status")
        if candidate_status == "partial_candidate_needs_review":
            report.setdefault("issues", []).append(
                "Candidate geometry covers only part of the requested directional route set."
            )
            report["review_requirements"].append(
                "Reconstruct and review every requested direction before treating this as a complete route candidate."
            )
        report["passed"] = (
            bool(report.get("passed"))
            and graph_report["passed"]
            and candidate_status != "partial_candidate_needs_review"
        )
        report["status"] = "passed_structural_source_checks" if report["passed"] else "failed_or_incomplete"
        report["route_approval_status"] = "not_approved"
        report["candidate_artifact"] = _ref(candidate_record)
        report["roads_artifact"] = _ref(roads_record)
        report["restrictions_artifact"] = _ref(restrictions_record)
        report_bytes = json.dumps(
            report, ensure_ascii=False, allow_nan=False, sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        report_record = foundry.store_artifact(
            artifact_id=f"gazette-job-{scope.job_id}-{direction}-validation-report",
            version="1.0.0", content=report_bytes, created_by=scope.worker_id,
            media_type="application/json",
            format_name="Foundry Gazette Candidate Validation Report JSON",
            rights=roads_record.get("rights"),
            metadata={
                "artifact_role": "gazette_route_validation_report",
                "candidate_artifact": _ref(candidate_record),
                "roads_artifact": _ref(roads_record),
                "restrictions_artifact": _ref(restrictions_record),
                "turn_restriction_source_diagnostics": report["turn_restriction_source_diagnostics"],
                "validation_status": report["status"],
                "route_approval_status": "not_approved",
            },
        )
        return {
            "outcome": "continue",
            "checkpoint_updates": {
                "validation_report_artifact": _ref(report_record),
                "validation_status": report["status"],
                "validation_passed": report["passed"],
                "route_approval_status": "not_approved",
            },
            "artifact_refs": [{
                "artifact_id": report_record["artifact_id"],
                "version": report_record["version"],
            }],
            "detail": {
                "stage": "candidate_independently_validated",
                "validation_status": report["status"],
                "validation_passed": report["passed"],
                "unresolved_restriction_count": len(unresolved),
                "route_approval_status": "not_approved",
            },
        }

    return validation
