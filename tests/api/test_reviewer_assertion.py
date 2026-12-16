from __future__ import annotations

import base64
import json

import pytest

from tessellatum_foundry.api.identity import AuthenticatedPrincipal
from tessellatum_foundry.api.reviewer_assertion import ReviewerAssertionSigner


@pytest.fixture
def principal():
    return AuthenticatedPrincipal(
        issuer="https://identity.example.test/",
        subject="reviewer-17",
        audience="foundry-api",
        tenant_id="tenant-a",
        project_id="project-a",
        actions=frozenset({"gazette.review.submit"}),
    )


@pytest.fixture
def artifacts():
    return {
        "queue_artifact": {
            "artifact_id": "queue:17",
            "version": "1.0.0",
            "checksum": "a" * 64,
        },
        "decision_artifact": {
            "artifact_id": "decision:17",
            "version": "1.0.0",
            "checksum": "b" * 64,
        },
    }


def signer():
    return ReviewerAssertionSigner(b"x" * 32, key_id="review-key-1")


def issue(principal, artifacts, **kwargs):
    now = kwargs.pop("now", 1_800_000_000)
    return signer().issue(
        principal,
        job_id="job:17",
        **artifacts,
        now=now,
        **kwargs,
    )


def test_assertion_contains_only_resolved_identity_and_narrow_job_scope(principal, artifacts):
    claims = signer().verify_for_testing(
        issue(principal, artifacts), now=1_800_000_030
    )
    assert claims == {
        "aud": "foundry:gazette-review-resume",
        "decision_artifact": artifacts["decision_artifact"],
        "exp": 1_800_000_060,
        "iat": 1_800_000_000,
        "iss": principal.issuer,
        "job_id": "job:17",
        "queue_artifact": artifacts["queue_artifact"],
        "sub": principal.subject,
        "tenant_id": principal.tenant_id,
        "project_id": principal.project_id,
        "v": 1,
    }


def test_assertion_rejects_principal_without_review_authority(artifacts):
    denied = AuthenticatedPrincipal(
        issuer="https://identity.example.test/",
        subject="reader",
        audience="foundry-api",
        tenant_id="tenant-a",
        project_id="project-a",
        actions=frozenset({"jobs:read"}),
    )
    with pytest.raises(PermissionError):
        issue(denied, artifacts)


@pytest.mark.parametrize("ttl", [0, 121, True, "60"])
def test_assertion_rejects_invalid_lifetime(principal, artifacts, ttl):
    with pytest.raises(ValueError):
        issue(principal, artifacts, ttl_seconds=ttl)


def test_assertion_rejects_short_or_invalid_secret():
    with pytest.raises(ValueError):
        ReviewerAssertionSigner(b"too-short", key_id="review-key-1")


def test_assertion_rejects_bad_artifact_checksum(principal, artifacts):
    bad = {
        **artifacts,
        "decision_artifact": {
            **artifacts["decision_artifact"],
            "checksum": "not-a-checksum",
        },
    }
    with pytest.raises(ValueError):
        issue(principal, bad)


def test_assertion_rejects_tampered_claims(principal, artifacts):
    assertion = issue(principal, artifacts)
    parts = assertion.split(".")
    claims = json.loads(
        base64.urlsafe_b64decode(parts[2] + "=" * (-len(parts[2]) % 4))
    )
    claims["sub"] = "forged-reviewer"
    payload = base64.urlsafe_b64encode(
        json.dumps(claims, sort_keys=True, separators=(",", ":")).encode()
    ).rstrip(b"=").decode()
    tampered = ".".join([parts[0], parts[1], payload, parts[3]])
    with pytest.raises(ValueError, match="signature"):
        signer().verify_for_testing(tampered, now=1_800_000_030)


def test_assertion_rejects_expired_or_future_assertions(principal, artifacts):
    assertion = issue(principal, artifacts)
    with pytest.raises(ValueError, match="expired"):
        signer().verify_for_testing(assertion, now=1_800_000_060)
    future = issue(principal, artifacts, now=1_800_000_100)
    with pytest.raises(ValueError, match="expired"):
        signer().verify_for_testing(future, now=1_800_000_000)


def test_assertion_is_bound_to_configured_key_id(principal, artifacts):
    assertion = issue(principal, artifacts)
    other = ReviewerAssertionSigner(b"x" * 32, key_id="other-key")
    with pytest.raises(ValueError, match="key ID"):
        other.verify_for_testing(assertion, now=1_800_000_030)
