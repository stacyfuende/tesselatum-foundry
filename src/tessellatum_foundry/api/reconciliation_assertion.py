"""Short-lived assertions for evidence-bound analyst reconciliation."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from tessellatum_foundry.api.identity import AuthenticatedPrincipal

_AUDIENCE = "foundry:stage-effect-reconciliation"
_MAX_TTL_SECONDS = 120
_EVIDENCE_FIELDS = {"method", "reference", "artifact_id", "version", "checksum"}


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


class ReconciliationAssertionSigner:
    """Mint assertions only after trusted API-side evidence verification."""

    def __init__(self, secret: bytes, *, key_id: str) -> None:
        if not isinstance(secret, bytes) or len(secret) < 32:
            raise ValueError("Reconciliation assertion secret must contain at least 32 random bytes.")
        if not isinstance(key_id, str) or not key_id.strip() or "." in key_id:
            raise ValueError("A non-empty key ID without periods is required.")
        self._secret = secret
        self._key_id = key_id

    def issue(
        self, principal: AuthenticatedPrincipal, *, effect_id: str,
        evidence: dict[str, str], result: dict[str, Any],
        ttl_seconds: int = 60, now: int | None = None,
    ) -> str:
        if not isinstance(principal, AuthenticatedPrincipal):
            raise ValueError("A trusted authenticated principal is required.")
        if "gazette.reconciliation.resolve" not in principal.actions:
            raise PermissionError("Principal is not authorized to reconcile stage effects.")
        if not isinstance(effect_id, str) or not effect_id.strip():
            raise ValueError("A stage-effect ID is required.")
        if not isinstance(evidence, dict) or set(evidence) != _EVIDENCE_FIELDS:
            raise ValueError("Evidence must bind method, reference and immutable Artifact identity.")
        if any(not isinstance(v, str) or not v.strip() for v in evidence.values()):
            raise ValueError("Evidence fields must be non-empty strings.")
        checksum = evidence["checksum"]
        if len(checksum) != 64 or any(c not in "0123456789abcdef" for c in checksum):
            raise ValueError("Evidence checksum must be a lowercase SHA-256 digest.")
        if not isinstance(result, dict) or not result:
            raise ValueError("A non-empty verified result object is required.")
        if (not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool)
                or not 1 <= ttl_seconds <= _MAX_TTL_SECONDS):
            raise ValueError("Assertion lifetime must be between 1 and 120 seconds.")
        issued_at = int(time.time()) if now is None else now
        if not isinstance(issued_at, int) or isinstance(issued_at, bool) or issued_at < 0:
            raise ValueError("Assertion issue time must be a non-negative integer.")
        claims = {
            "aud": _AUDIENCE, "effect_id": effect_id,
            "evidence": dict(evidence), "exp": issued_at + ttl_seconds,
            "iat": issued_at, "iss": principal.issuer, "sub": principal.subject,
            "tenant_id": principal.tenant_id, "project_id": principal.project_id,
            "result": result, "v": "1",
        }
        payload = _b64url(_canonical(claims))
        signed = f"v1.{self._key_id}.{payload}"
        signature = _b64url(hmac.new(self._secret, signed.encode("ascii"), hashlib.sha256).digest())
        return f"{signed}.{signature}"
