"""Short-lived signed assertions for database-verified human review.

The signer must be held only by the trusted API process. Callers never supply
identity claims; they are derived from an AuthenticatedPrincipal.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from tessellatum_foundry.api.identity import AuthenticatedPrincipal


_AUDIENCE = "foundry:gazette-review-resume"
_MAX_TTL_SECONDS = 120
_REQUIRED_ARTIFACT_FIELDS = {"artifact_id", "version", "checksum"}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _canonical_json(value: dict[str, Any]) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _artifact_reference(value: dict[str, str], label: str) -> dict[str, str]:
    if not isinstance(value, dict) or set(value) != _REQUIRED_ARTIFACT_FIELDS:
        raise ValueError(f"{label} must contain artifact_id, version and checksum.")
    if any(not isinstance(value[key], str) or not value[key].strip() for key in value):
        raise ValueError(f"{label} fields must be non-empty strings.")
    if len(value["checksum"]) != 64 or any(
        char not in "0123456789abcdef" for char in value["checksum"]
    ):
        raise ValueError(f"{label} checksum must be a lowercase SHA-256 digest.")
    return {key: value[key] for key in ("artifact_id", "version", "checksum")}


class ReviewerAssertionSigner:
    """Mint narrow, short-lived assertions after API-side identity/evidence checks."""

    def __init__(self, secret: bytes, *, key_id: str) -> None:
        if not isinstance(secret, bytes) or len(secret) < 32:
            raise ValueError("Reviewer assertion secret must contain at least 32 random bytes.")
        if not isinstance(key_id, str) or not key_id.strip() or "." in key_id:
            raise ValueError("A non-empty key ID without periods is required.")
        self._secret = secret
        self._key_id = key_id

    def issue(
        self,
        principal: AuthenticatedPrincipal,
        *,
        job_id: str,
        queue_artifact: dict[str, str],
        decision_artifact: dict[str, str],
        ttl_seconds: int = 60,
        now: int | None = None,
    ) -> str:
        if not isinstance(principal, AuthenticatedPrincipal):
            raise ValueError("A trusted authenticated principal is required.")
        if "gazette.review.submit" not in principal.actions:
            raise PermissionError("Principal is not authorized to submit Gazette review.")
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("A Job ID is required.")
        if (
            not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool)
            or not 1 <= ttl_seconds <= _MAX_TTL_SECONDS
        ):
            raise ValueError("Reviewer assertion lifetime must be between 1 and 120 seconds.")
        issued_at = int(time.time()) if now is None else now
        if not isinstance(issued_at, int) or isinstance(issued_at, bool) or issued_at < 0:
            raise ValueError("Assertion issue time must be a non-negative integer.")
        claims = {
            "aud": _AUDIENCE,
            "decision_artifact": _artifact_reference(decision_artifact, "decision_artifact"),
            "exp": issued_at + ttl_seconds,
            "iat": issued_at,
            "iss": principal.issuer,
            "job_id": job_id,
            "queue_artifact": _artifact_reference(queue_artifact, "queue_artifact"),
            "sub": principal.subject,
            "tenant_id": principal.tenant_id,
            "project_id": principal.project_id,
            "v": 1,
        }
        payload = _b64url(_canonical_json(claims))
        signed = f"v1.{self._key_id}.{payload}"
        signature = _b64url(hmac.new(self._secret, signed.encode("ascii"), hashlib.sha256).digest())
        return f"{signed}.{signature}"

    def verify_for_testing(self, assertion: str, *, now: int | None = None) -> dict[str, Any]:
        """Verify an assertion locally for tests; production DB repeats verification."""
        if not isinstance(assertion, str):
            raise ValueError("Reviewer assertion must be a string.")
        parts = assertion.split(".")
        if len(parts) != 4 or parts[0] != "v1" or parts[1] != self._key_id:
            raise ValueError("Reviewer assertion format or key ID is invalid.")
        signed = ".".join(parts[:3])
        expected = hmac.new(self._secret, signed.encode("ascii"), hashlib.sha256).digest()
        try:
            supplied = base64.urlsafe_b64decode(parts[3] + "=" * (-len(parts[3]) % 4))
            payload = base64.urlsafe_b64decode(parts[2] + "=" * (-len(parts[2]) % 4))
            claims = json.loads(payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("Reviewer assertion encoding is invalid.") from error
        if not hmac.compare_digest(expected, supplied):
            raise ValueError("Reviewer assertion signature is invalid.")
        if not isinstance(claims, dict) or claims.get("aud") != _AUDIENCE or claims.get("v") != 1:
            raise ValueError("Reviewer assertion claims are invalid.")
        current = int(time.time()) if now is None else now
        issued_at, expires_at = claims.get("iat"), claims.get("exp")
        if (
            not isinstance(issued_at, int) or isinstance(issued_at, bool)
            or not isinstance(expires_at, int) or isinstance(expires_at, bool)
            or issued_at > current + 30 or expires_at <= current
            or expires_at <= issued_at or expires_at - issued_at > _MAX_TTL_SECONDS
        ):
            raise ValueError("Reviewer assertion is expired or has invalid time bounds.")
        return claims
