from __future__ import annotations

import hashlib

import pytest

from tessellatum_foundry.api.reviewer_assertion import ReviewerAssertionSigner
from tessellatum_foundry.api.identity import (
    AuthenticatedPrincipal,
    AuthenticationError,
    AuthorizationError,
)
from tessellatum_foundry.execution.gazette_review_resume import (
    PostgresGazetteReviewArtifactVerifier,
    resume_gazette_review_job,
)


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
                    "artifact_id": "queue-1", "version": "1.0.0", "checksum": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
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

    def verify_reference(
        self, reference, *, tenant_id, project_id, expected_role, parent_reference=None
    ):
        self.calls.append((reference, tenant_id, project_id, expected_role, parent_reference))


def principal(actions=frozenset({"gazette.review.submit"})):
    return AuthenticatedPrincipal(
        issuer="https://identity.example",
        subject="analyst-7",
        audience="foundry-api",
        tenant_id="tenant-1",
        project_id="project-1",
        actions=actions,
    )


def assertion_signer():
    return ReviewerAssertionSigner(b"x" * 32, key_id="test-review")


def payload():
    return {
        "job_id": "job-1",
        "queue_artifact": {
            "artifact_id": "queue-1", "version": "1.0.0", "checksum": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        },
        "decision_artifact": {
            "artifact_id": "decision-1", "version": "1.0.0", "checksum": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        },
    }


def test_resume_binds_verified_decision_to_trusted_principal_and_scope():
    repository, verifier = Repository(), Verifier()
    signer = assertion_signer()
    result = resume_gazette_review_job(
        repository, Resolver(principal()), verifier,
        authorization="Bearer valid", payload=payload(), assertion_signer=signer,
    )
    assert result["status"] == "queued"
    claims = signer.verify_for_testing(repository.resume_args["assertion"])
    assert claims["tenant_id"] == "tenant-1"
    assert claims["project_id"] == "project-1"
    assert claims["sub"] == "analyst-7"
    assert claims["iss"] == "https://identity.example"
    assert verifier.calls[0][1:4] == (
        "tenant-1", "project-1", "gazette_route_review_queue"
    )
    assert verifier.calls[1][4] == payload()["queue_artifact"]


def test_resume_rejects_invalid_or_expired_credential():
    with pytest.raises(AuthenticationError):
        resume_gazette_review_job(
            Repository(), Resolver(), Verifier(),
            authorization="Bearer expired", payload=payload(), assertion_signer=assertion_signer(),
        )


def test_resume_requires_review_action():
    with pytest.raises(AuthorizationError):
        resume_gazette_review_job(
            Repository(), Resolver(principal(frozenset({"gazette.read"}))), Verifier(),
            authorization="Bearer valid", payload=payload(), assertion_signer=assertion_signer(),
        )


def test_resume_rejects_caller_supplied_cross_tenant_scope():
    request = {**payload(), "tenant_id": "another-tenant"}
    with pytest.raises(AuthorizationError):
        resume_gazette_review_job(
            Repository(), Resolver(principal()), Verifier(),
            authorization="Bearer valid", payload=request, assertion_signer=assertion_signer(),
        )


def test_resume_rejects_stale_queue_snapshot_before_verifying_decision():
    request = payload()
    request["queue_artifact"] = {
        "artifact_id": "old-queue", "version": "1.0.0", "checksum": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
    }
    verifier = Verifier()
    with pytest.raises(ValueError, match="different review queue snapshot"):
        resume_gazette_review_job(
            Repository(), Resolver(principal()), verifier,
            authorization="Bearer valid", payload=request, assertion_signer=assertion_signer(),
        )
    assert verifier.calls == []


class FakeCatalog:
    def __init__(self, record, content):
        self.record = record
        self.content = content
        self.lookup = None

    def get(self, **kwargs):
        self.lookup = kwargs
        return self.record

    def read_bytes(self, **kwargs):
        assert kwargs["tenant_id"] == self.lookup["tenant_id"]
        return self.content


def _artifact_record(artifact_id, content, *, role, parent=None):
    return {
        "artifact_id": artifact_id,
        "version": "1.0.0",
        "created_by": "analyst",
        "media_type": "application/json",
        "size_bytes": len(content),
        "checksum": {"algorithm": "sha256", "value": hashlib.sha256(content).hexdigest()},
        "storage": {"provider": "test", "object_key": "opaque"},
        "metadata": {
            "artifact_role": role,
            **({"parent_queue_artifact": parent} if parent else {}),
        },
    }


def test_postgres_verifier_uses_authoritative_scope_and_checks_parent_and_bytes():
    queue_bytes = b'{"queue":true}'
    queue_ref = {
        "artifact_id": "queue-1",
        "version": "1.0.0",
        "checksum": hashlib.sha256(queue_bytes).hexdigest(),
    }
    decision_bytes = b'{"decision":"selected"}'
    decision_ref = {
        "artifact_id": "decision-1",
        "version": "1.0.0",
        "checksum": hashlib.sha256(decision_bytes).hexdigest(),
    }
    decision_record = _artifact_record(
        "decision-1", decision_bytes,
        role="gazette_route_review_queue",
        parent=queue_ref,
    )
    catalog = FakeCatalog(
        {"scope": {"tenant_id": "tenant-1", "project_id": "project-1"},
         "artifact": decision_record},
        decision_bytes,
    )
    verifier = PostgresGazetteReviewArtifactVerifier(catalog)
    verifier.verify_reference(
        decision_ref,
        tenant_id="tenant-1",
        project_id="project-1",
        expected_role="gazette_route_review_queue",
        parent_reference=queue_ref,
    )
    assert catalog.lookup == {
        "tenant_id": "tenant-1", "project_id": "project-1",
        "artifact_id": "decision-1", "version": "1.0.0",
    }


def test_postgres_verifier_fails_closed_on_cross_tenant_catalog_record():
    content = b'{"queue":true}'
    reference = {
        "artifact_id": "queue-1",
        "version": "1.0.0",
        "checksum": hashlib.sha256(content).hexdigest(),
    }
    record = _artifact_record("queue-1", content, role="gazette_route_review_queue")
    catalog = FakeCatalog(
        {"scope": {"tenant_id": "tenant-other", "project_id": "project-1"},
         "artifact": record},
        content,
    )
    with pytest.raises(ValueError, match="outside the authorized scope"):
        PostgresGazetteReviewArtifactVerifier(catalog).verify_reference(
            reference,
            tenant_id="tenant-1",
            project_id="project-1",
            expected_role="gazette_route_review_queue",
        )


def test_postgres_verifier_rejects_corrupt_object_bytes():
    content = b'{"queue":true}'
    reference = {
        "artifact_id": "queue-1",
        "version": "1.0.0",
        "checksum": hashlib.sha256(content).hexdigest(),
    }
    record = _artifact_record("queue-1", content, role="gazette_route_review_queue")
    catalog = FakeCatalog(
        {"scope": {"tenant_id": "tenant-1", "project_id": "project-1"},
         "artifact": record},
        b"corrupt",
    )
    with pytest.raises(ValueError, match="bytes do not match"):
        PostgresGazetteReviewArtifactVerifier(catalog).verify_reference(
            reference,
            tenant_id="tenant-1",
            project_id="project-1",
            expected_role="gazette_route_review_queue",
        )
