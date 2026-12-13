"""Trusted analyst review-resume boundary for Gazette route Jobs."""
from __future__ import annotations

from typing import Any, Protocol

from tessellatum_foundry.api.identity import (
    PrincipalResolver,
    reject_untrusted_scope,
    resolve_principal,
)


class GazetteReviewArtifactVerifier(Protocol):
    """Trusted Artifact-store adapter that verifies immutable role and lineage."""

    def verify_reference(
        self,
        reference: dict[str, str],
        *,
        expected_role: str,
        parent_reference: dict[str, str] | None = None,
    ) -> None:
        """Raise when checksum, role, existence or parent lineage is invalid."""
        ...


class FileSystemGazetteReviewArtifactVerifier:
    """Verify review Artifact metadata, bytes, role and direct parent lineage.

    The injected store must expose get_artifact(artifact_id, version) and
    read_bytes(record), as FileSystemArtifactStore does.
    """

    def __init__(self, artifact_store: Any) -> None:
        self._store = artifact_store

    def verify_reference(
        self,
        reference: dict[str, str],
        *,
        expected_role: str,
        parent_reference: dict[str, str] | None = None,
    ) -> None:
        if not isinstance(reference, dict) or set(reference) != {"artifact_id", "version", "checksum"}:
            raise ValueError("Artifact reference must contain artifact_id, version and checksum.")
        if not all(isinstance(reference[key], str) and reference[key].strip() for key in reference):
            raise ValueError("Artifact reference fields must be non-empty strings.")
        record = self._store.get_artifact(reference["artifact_id"], reference["version"])
        checksum = record.get("checksum", {})
        if checksum.get("algorithm") != "sha256" or checksum.get("value") != reference["checksum"]:
            raise ValueError("Artifact checksum does not match the submitted reference.")
        if record.get("media_type") != "application/json":
            raise ValueError("Review Artifact must use application/json.")
        metadata = record.get("metadata") or {}
        if metadata.get("artifact_role") != expected_role:
            raise ValueError("Artifact has an unexpected review role.")
        # Reading through the store verifies the immutable object bytes against
        # the checksum recorded in Artifact metadata.
        self._store.read_bytes(record)
        if parent_reference is not None:
            expected_parent = {
                "artifact_id": parent_reference["artifact_id"],
                "version": parent_reference["version"],
                "checksum": parent_reference["checksum"],
            }
            if metadata.get("parent_queue_artifact") != expected_parent:
                raise ValueError("Decision Artifact is not a direct child of the paused queue snapshot.")


def resume_gazette_review_job(
    repository: Any,
    resolver: PrincipalResolver,
    artifact_verifier: GazetteReviewArtifactVerifier,
    *,
    authorization: str | None,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Authenticate reviewer, verify immutable evidence, then atomically requeue.

    This is a service boundary, not an HTTP route. A host API may call it only
    after supplying its verified bearer credential and trusted Artifact adapter.
    """
    principal = resolve_principal(
        resolver, authorization, action="gazette.review.submit"
    )
    reject_untrusted_scope(payload, principal)
    job_id = payload.get("job_id")
    queue_artifact = payload.get("queue_artifact")
    decision_artifact = payload.get("decision_artifact")
    if not isinstance(job_id, str) or not job_id.strip():
        raise ValueError("job_id is required.")
    if not isinstance(queue_artifact, dict) or not isinstance(decision_artifact, dict):
        raise ValueError("queue_artifact and decision_artifact are required objects.")

    job = repository.get(
        tenant_id=principal.tenant_id,
        project_id=principal.project_id,
        job_id=job_id,
    )
    checkpoint = job.get("checkpoint") or {}
    waiting_stage = checkpoint.get("waiting_at_stage")
    if waiting_stage == "road_review":
        queue_field = "road_review_queue"
        decision_role = "gazette_route_review_queue"
    elif waiting_stage == "place_review":
        queue_field = "place_review_queue"
        decision_role = "gazette_place_review_queue"
    else:
        raise ValueError("Job is not paused at a supported Gazette review gate.")

    expected_queue = checkpoint.get(queue_field)
    if not isinstance(expected_queue, dict):
        raise ValueError("Paused Job has no immutable review queue reference.")
    for key in ("artifact_id", "version", "checksum"):
        if queue_artifact.get(key) != expected_queue.get(key):
            raise ValueError("Submitted decision targets a different review queue snapshot.")

    artifact_verifier.verify_reference(
        queue_artifact,
        expected_role=(
            "gazette_route_review_queue"
            if waiting_stage == "road_review"
            else "gazette_place_review_queue"
        ),
    )
    artifact_verifier.verify_reference(
        decision_artifact,
        expected_role=decision_role,
        parent_reference=queue_artifact,
    )
    return repository.resume_after_gazette_review(
        tenant_id=principal.tenant_id,
        project_id=principal.project_id,
        job_id=job_id,
        queue_artifact=queue_artifact,
        decision_artifact=decision_artifact,
        reviewer_subject=principal.issuer + "|" + principal.subject,
    )
