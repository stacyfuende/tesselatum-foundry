from __future__ import annotations

import pytest

from tessellatum_foundry.api.identity import (
    AuthenticatedPrincipal,
    AuthenticationError,
    AuthorizationError,
)
from tessellatum_foundry.execution.gazette_review_resume import resume_gazette_review_job


class Resolver:
    def __init__(self, principal=None):
        self.principal = principal

    def resolve(self, token):
        return self.principal if token == "valid" else None


class Repository:
    def __init__(self):
        self.job = {
            "job_id": "job-1",
            "status": "waiting_for_review",
            "checkpoint": {
                "waiting_at_stage": "road_review",
                "road_review_queue": {
                    "artifact_id": "queue-1", "version": "1.0.0", "checksum": "queue-hash"
                },
            },
        }
        self.resume_args = None

    def get(self, **kwargs):
        return self.job

    def resume_after_gazette_review(self, **kwargs):
        self.resume_args = kwargs
        return {"status": "queued", **kwargs}


class Verifier:
    def __init__(self):
        self.calls = []

    def verify_reference(self, reference, *, expected_role, parent_reference=None):
        self.calls.append((reference, expected_role, parent_reference))


def principal(actions=frozenset({"gazette.review.submit"})):
    return AuthenticatedPrincipal(
        issuer="https://identity.example",
        subject="analyst-7",
        audience="foundry-api",
        tenant_id="tenant-1",
        project_id="project-1",
        actions=actions,
    )


def payload():
    return {
        "job_id": "job-1",
        "queue_artifact": {
            "artifact_id": "queue-1", "version": "1.0.0", "checksum": "queue-hash"
        },
        "decision_artifact": {
            "artifact_id": "decision-1", "version": "1.0.0", "checksum": "decision-hash"
        },
    }


def test_resume_binds_verified_decision_to_trusted_principal_and_scope():
    repository, verifier = Repository(), Verifier()
    result = resume_gazette_review_job(
        repository, Resolver(principal()), verifier,
        authorization="Bearer valid", payload=payload(),
    )
    assert result["status"] == "queued"
    assert repository.resume_args["tenant_id"] == "tenant-1"
    assert repository.resume_args["reviewer_subject"] == "https://identity.example|analyst-7"
    assert verifier.calls[1][1] == "gazette_route_review_queue"
    assert verifier.calls[1][2] == payload()["queue_artifact"]


def test_resume_rejects_invalid_or_expired_credential():
    with pytest.raises(AuthenticationError):
        resume_gazette_review_job(
            Repository(), Resolver(), Verifier(),
            authorization="Bearer expired", payload=payload(),
        )


def test_resume_requires_review_action():
    with pytest.raises(AuthorizationError):
        resume_gazette_review_job(
            Repository(), Resolver(principal(frozenset({"gazette.read"}))), Verifier(),
            authorization="Bearer valid", payload=payload(),
        )


def test_resume_rejects_caller_supplied_cross_tenant_scope():
    request = {**payload(), "tenant_id": "another-tenant"}
    with pytest.raises(AuthorizationError):
        resume_gazette_review_job(
            Repository(), Resolver(principal()), Verifier(),
            authorization="Bearer valid", payload=request,
        )


def test_resume_rejects_stale_queue_snapshot_before_verifying_decision():
    request = payload()
    request["queue_artifact"] = {
        "artifact_id": "old-queue", "version": "1.0.0", "checksum": "old-hash"
    }
    verifier = Verifier()
    with pytest.raises(ValueError, match="different review queue snapshot"):
        resume_gazette_review_job(
            Repository(), Resolver(principal()), verifier,
            authorization="Bearer valid", payload=request,
        )
    assert verifier.calls == []



def test_filesystem_verifier_checks_checksum_role_and_parent_lineage(tmp_path):
    import hashlib

    from tessellatum_foundry.execution.gazette_review_resume import (
        FileSystemGazetteReviewArtifactVerifier,
    )
    from tessellatum_foundry.storage.artifacts import FileSystemArtifactStore

    store = FileSystemArtifactStore(tmp_path / "artifacts")
    queue_bytes = b'{"status":"pending"}'
    queue = store.put_bytes(
        artifact_id="queue-1", version="1.0.0", content=queue_bytes,
        created_by="test", media_type="application/json",
        format_name="review-queue",
        metadata={"artifact_role": "gazette_route_review_queue"},
    )
    parent = {
        "artifact_id": queue["artifact_id"],
        "version": queue["version"],
        "checksum": queue["checksum"]["value"],
    }
    decision = store.put_bytes(
        artifact_id="decision-1", version="1.0.0", content=b'{"status":"reviewed"}',
        created_by="test", media_type="application/json",
        format_name="review-decision",
        metadata={
            "artifact_role": "gazette_route_review_queue",
            "parent_queue_artifact": parent,
        },
    )
    verifier = FileSystemGazetteReviewArtifactVerifier(store)
    verifier.verify_reference(parent, expected_role="gazette_route_review_queue")
    verifier.verify_reference(
        {
            "artifact_id": decision["artifact_id"],
            "version": decision["version"],
            "checksum": decision["checksum"]["value"],
        },
        expected_role="gazette_route_review_queue",
        parent_reference=parent,
    )

    with pytest.raises(ValueError, match="checksum"):
        verifier.verify_reference(
            {**parent, "checksum": hashlib.sha256(b"wrong").hexdigest()},
            expected_role="gazette_route_review_queue",
        )

    with pytest.raises(ValueError, match="direct child"):
        verifier.verify_reference(
            {
                "artifact_id": decision["artifact_id"],
                "version": decision["version"],
                "checksum": decision["checksum"]["value"],
            },
            expected_role="gazette_route_review_queue",
            parent_reference={**parent, "checksum": "different"},
        )
