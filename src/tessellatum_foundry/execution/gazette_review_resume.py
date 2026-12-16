"""Trusted analyst review-resume boundary for Gazette route Jobs."""
from __future__ import annotations

from typing import Any, Protocol

from tessellatum_foundry.api.reviewer_assertion import ReviewerAssertionSigner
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
        tenant_id: str,
        project_id: str,
        expected_role: str,
        parent_reference: dict[str, str] | None = None,
    ) -> None:
        """Raise when scoped checksum, role, existence or parent lineage is invalid."""
        ...


class FileSystemGazetteReviewArtifactVerifier:
    """Development-only verifier for the single-tenant local filesystem store.

    This adapter does not provide tenant isolation. Multi-tenant API composition
    must use PostgresGazetteReviewArtifactVerifier instead.
    """

    def __init__(self, artifact_store: Any) -> None:
        self._store = artifact_store

    def verify_reference(
        self,
        reference: dict[str, str],
        *,
        tenant_id: str,
        project_id: str,
        expected_role: str,
        parent_reference: dict[str, str] | None = None,
    ) -> None:
        del tenant_id, project_id  # Local adapter is explicitly single-tenant.
        _validate_reference(reference)
        record = self._store.get_artifact(reference["artifact_id"], reference["version"])
        _verify_record(
            record,
            reference=reference,
            expected_role=expected_role,
            parent_reference=parent_reference,
        )
        self._store.read_bytes(record)


class PostgresGazetteReviewArtifactVerifier:
    """Tenant/project-scoped review verifier backed by the immutable catalog."""

    def __init__(self, artifact_catalog: Any) -> None:
        if artifact_catalog is None:
            raise ValueError("A tenant-scoped Artifact catalog is required.")
        self._catalog = artifact_catalog

    def verify_reference(
        self,
        reference: dict[str, str],
        *,
        tenant_id: str,
        project_id: str,
        expected_role: str,
        parent_reference: dict[str, str] | None = None,
    ) -> None:
        _validate_reference(reference)
        record = self._catalog.get(
            tenant_id=tenant_id,
            project_id=project_id,
            artifact_id=reference["artifact_id"],
            version=reference["version"],
        )
        scope = record.get("scope") if isinstance(record, dict) else None
        if scope != {"tenant_id": tenant_id, "project_id": project_id}:
            raise ValueError("Artifact catalog returned a record outside the authorized scope.")
        artifact = record.get("artifact")
        if not isinstance(artifact, dict):
            raise ValueError("Artifact catalog record is malformed.")
        _verify_record(
            artifact,
            reference=reference,
            expected_role=expected_role,
            parent_reference=parent_reference,
        )
        content = self._catalog.read_bytes(
            tenant_id=tenant_id,
            project_id=project_id,
            artifact_id=reference["artifact_id"],
            version=reference["version"],
        )
        import hashlib

        if not isinstance(content, bytes) or hashlib.sha256(content).hexdigest() != reference["checksum"]:
            raise ValueError("Review Artifact bytes do not match the submitted checksum.")


def _validate_reference(reference: dict[str, str]) -> None:
    if not isinstance(reference, dict) or set(reference) != {"artifact_id", "version", "checksum"}:
        raise ValueError("Artifact reference must contain artifact_id, version and checksum.")
    if not all(isinstance(reference[key], str) and reference[key].strip() for key in reference):
        raise ValueError("Artifact reference fields must be non-empty strings.")


def _verify_record(
    record: dict[str, Any],
    *,
    reference: dict[str, str],
    expected_role: str,
    parent_reference: dict[str, str] | None,
) -> None:
    checksum = record.get("checksum", {})
    if checksum.get("algorithm") != "sha256" or checksum.get("value") != reference["checksum"]:
        raise ValueError("Artifact checksum does not match the submitted reference.")
    if record.get("media_type") != "application/json":
        raise ValueError("Review Artifact must use application/json.")
    metadata = record.get("metadata") or {}
    if metadata.get("artifact_role") != expected_role:
        raise ValueError("Artifact has an unexpected review role.")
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
    assertion_signer: ReviewerAssertionSigner,
) -> dict[str, Any]:
    """Authenticate reviewer, verify immutable evidence, then atomically requeue."""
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

    scope = {"tenant_id": principal.tenant_id, "project_id": principal.project_id}
    artifact_verifier.verify_reference(
        queue_artifact,
        **scope,
        expected_role=decision_role,
    )
    artifact_verifier.verify_reference(
        decision_artifact,
        **scope,
        expected_role=decision_role,
        parent_reference=queue_artifact,
    )
    assertion = assertion_signer.issue(
        principal,
        job_id=job_id,
        queue_artifact=queue_artifact,
        decision_artifact=decision_artifact,
    )
    return repository.resume_after_gazette_review(assertion=assertion)
