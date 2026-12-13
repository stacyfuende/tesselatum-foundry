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
    assert verifier.calls[1][1] == "gazette_route_road_review_decisions"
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
