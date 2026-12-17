"""Final immutable Gazette workflow report stage."""
from __future__ import annotations

import json
from typing import Any

from tessellatum_foundry.api.worker_identity import WorkerJobScope


class GazetteReportStageError(ValueError):
    """Final Gazette report inputs do not match the immutable workflow lineage."""


def _ref(record: dict[str, Any]) -> dict[str, str]:
    checksum = record.get("checksum")
    if not isinstance(checksum, dict):
        raise GazetteReportStageError("Artifact checksum is missing.")
    reference = {
        "artifact_id": record.get("artifact_id"),
        "version": record.get("version"),
        "checksum": checksum.get("value"),
    }
    if any(not isinstance(value, str) or not value.strip() for value in reference.values()):
        raise GazetteReportStageError("Artifact reference is incomplete.")
    return reference


def _read(foundry: Any, reference: dict[str, Any], role: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(reference, dict) or not all(
        isinstance(reference.get(key), str) and reference[key].strip()
        for key in ("artifact_id", "version", "checksum")
    ):
        raise GazetteReportStageError(f"Exact {role} Artifact reference is required.")
    record = foundry.get_artifact(reference["artifact_id"], reference["version"])
    if _ref(record) != {key: reference[key] for key in ("artifact_id", "version", "checksum")}:
        raise GazetteReportStageError(f"{role} Artifact checksum differs from checkpoint.")
    if record.get("metadata", {}).get("artifact_role") != role:
        raise GazetteReportStageError(f"Artifact does not have the expected {role} role.")
    try:
        document = json.loads(foundry.read_artifact(record).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GazetteReportStageError(f"{role} Artifact is not valid UTF-8 JSON.") from error
    if not isinstance(document, dict):
        raise GazetteReportStageError(f"{role} Artifact must contain a JSON object.")
    return record, document


def create_gazette_report_handler():
    """Create a final report handler; validation failure is reported, never hidden."""
    def report(
        *, foundry: Any, scope: WorkerJobScope, artifacts: Any,
        request: dict[str, Any], checkpoint: dict[str, Any],
    ) -> dict[str, Any]:
        reconstruction_record, reconstruction = _read(
            foundry, checkpoint.get("reconstruction_report_artifact"),
            "gazette_route_reconstruction_report",
        )
        validation_record, validation = _read(
            foundry, checkpoint.get("validation_report_artifact"),
            "gazette_route_validation_report",
        )
        candidate_ref = checkpoint.get("candidate_artifact")
        if not isinstance(candidate_ref, dict):
            raise GazetteReportStageError("Candidate geometry reference is missing.")
        candidate_record = foundry.get_artifact(candidate_ref["artifact_id"], candidate_ref["version"])
        if (
            _ref(candidate_record) != candidate_ref
            or candidate_record.get("metadata", {}).get("artifact_role") != "gazette_route_candidate_geometry"
            or candidate_record.get("media_type") != "application/vnd.tessellatum.spatial-feature-collection+json"
            or candidate_record.get("spatial", {}).get("crs") != {"authority": "EPSG", "code": 4326}
        ):
            raise GazetteReportStageError("Candidate geometry checksum, role or CRS differs from checkpoint.")
        if reconstruction.get("candidate_geometry_artifact") != candidate_ref:
            raise GazetteReportStageError("Reconstruction report references a different candidate geometry.")
        if validation.get("candidate_artifact") != candidate_ref:
            raise GazetteReportStageError("Validation report references a different candidate geometry.")
        if (
            reconstruction.get("route_id") != request.get("route_id")
            or reconstruction.get("direction") != request.get("direction")
            or validation.get("candidate_artifact") != candidate_ref
        ):
            raise GazetteReportStageError("Final report inputs belong to a different Gazette route or direction.")
        candidate_status = reconstruction.get("status")
        validation_passed = validation.get("passed") is True
        unresolved_source_instruction_ids = (
            reconstruction.get("review_readiness", {}).get(
                "unresolved_non_road_instruction_ids", []
            )
        )
        if not isinstance(unresolved_source_instruction_ids, list):
            unresolved_source_instruction_ids = []
        partial_candidate = (
            candidate_status == "partial_candidate_needs_review"
            or bool(unresolved_source_instruction_ids)
        )
        incomplete_validation = (
            not validation_passed
            or validation.get("status") == "failed_or_incomplete"
        )
        if partial_candidate:
            workflow_status = "completed_with_incomplete_candidate"
            candidate_completeness = "partial"
        elif incomplete_validation:
            workflow_status = "completed_with_failed_or_incomplete_validation"
            candidate_completeness = "not_confirmed"
        else:
            workflow_status = "completed_with_review_requirements"
            candidate_completeness = "candidate_produced"

        summary = {
            "report_type": "gazette_route_workflow_summary",
            "report_version": "1.0.0",
            "route_id": request["route_id"],
            "direction": request["direction"],
            "workflow_status": workflow_status,
            "candidate_status": candidate_status,
            "candidate_completeness": candidate_completeness,
            "validation_status": validation.get("status"),
            "validation_passed": validation_passed,
            "review_readiness": reconstruction.get("review_readiness"),
            "place_review_readiness": reconstruction.get("place_review_readiness"),
            "unresolved_source_instruction_ids": unresolved_source_instruction_ids,
            "source_lineage": reconstruction.get("network_source_lineage"),
            "candidate_geometry_artifact": candidate_ref,
            "reconstruction_report_artifact": _ref(reconstruction_record),
            "validation_report_artifact": _ref(validation_record),
            "route_approval_status": "not_approved",
            "limitations": [
                "Workflow completion means the requested candidate and validation evidence were produced; it is not route approval.",
                "A partial candidate is explicitly reported as incomplete; successful fragments must not be treated as a complete route.",
                "A failed or incomplete validation remains visible and requires analyst review.",
                "OSM tags and geometry do not prove legal bus access or operational status.",
                "Gazette completeness, missing instructions, restriction coverage and operational suitability remain human review responsibilities.",
            ],
        }
        report_record = foundry.store_artifact(
            artifact_id=f"gazette-job-{scope.job_id}-{request['direction']}-workflow-report",
            version="1.0.0",
            content=json.dumps(
                summary, ensure_ascii=False, allow_nan=False,
                sort_keys=True, separators=(",", ":"),
            ).encode("utf-8"),
            created_by=scope.worker_id,
            media_type="application/json",
            format_name="Foundry Gazette Route Workflow Summary JSON",
            rights=candidate_record.get("rights"),
            metadata={
                "artifact_role": "gazette_route_workflow_report",
                "job_id": scope.job_id,
                "route_id": request["route_id"],
                "direction": request["direction"],
                "candidate_artifact": candidate_ref,
                "reconstruction_report_artifact": _ref(reconstruction_record),
                "validation_report_artifact": _ref(validation_record),
                "validation_status": validation.get("status"),
                "route_approval_status": "not_approved",
            },
        )
        return {
            "outcome": "succeeded",
            "checkpoint_updates": {
                "workflow_report_artifact": _ref(report_record),
                "route_approval_status": "not_approved",
                "workflow_status": summary["workflow_status"],
            },
            "artifact_refs": [{
                "artifact_id": report_record["artifact_id"],
                "version": report_record["version"],
            }],
            "detail": {
                "stage": "gazette_workflow_report_created",
                "validation_status": validation.get("status"),
                "validation_passed": bool(validation.get("passed")),
                "route_approval_status": "not_approved",
            },
        }

    return report
