"""Verified short-lived HS256 workload-token resolver for internal workers."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import re
import time
from collections.abc import Callable, Mapping
from typing import Any

from tessellatum_foundry.api.worker_identity import AuthenticatedWorker

_B64URL = re.compile(r"^[A-Za-z0-9_-]+$")


def _decode_segment(segment: str) -> bytes:
    if not isinstance(segment, str) or not segment or not _B64URL.fullmatch(segment):
        raise ValueError("Malformed token segment.")
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def _json_object(raw: bytes) -> dict[str, Any]:
    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON claim.")
            result[key] = value
        return result
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs)
    if not isinstance(value, dict):
        raise ValueError("JWT segment must be a JSON object.")
    return value


class HmacWorkerPrincipalResolver:
    """Validate short-lived HS256 JWTs against a server-owned worker registry."""

    def __init__(
        self, *, keys: Mapping[str, bytes], issuer: str, audience: str,
        workers: Mapping[str, Mapping[str, Any]],
        is_revoked: Callable[[str], bool] | None = None,
        clock: Callable[[], float] = time.time,
        clock_skew_seconds: int = 30,
        max_token_lifetime_seconds: int = 900,
    ) -> None:
        if not keys or any(
            not isinstance(kid, str) or not kid.strip()
            or not isinstance(key, bytes) or len(key) < 32
            for kid, key in keys.items()
        ):
            raise ValueError("At least one named HMAC key of 32 bytes or more is required.")
        if not isinstance(issuer, str) or not issuer.strip():
            raise ValueError("A trusted token issuer is required.")
        if not isinstance(audience, str) or not audience.strip():
            raise ValueError("A trusted token audience is required.")
        if not callable(clock) or (is_revoked is not None and not callable(is_revoked)):
            raise TypeError("clock and revocation lookup must be callable.")
        if not isinstance(clock_skew_seconds, int) or not 0 <= clock_skew_seconds <= 120:
            raise ValueError("clock_skew_seconds must be between 0 and 120.")
        if not isinstance(max_token_lifetime_seconds, int) or not 60 <= max_token_lifetime_seconds <= 3600:
            raise ValueError("max_token_lifetime_seconds must be between 60 and 3600.")
        if not isinstance(workers, Mapping) or not workers:
            raise ValueError("A trusted worker registry is required.")
        registry: dict[str, tuple[str, frozenset[str]]] = {}
        for subject, registration in workers.items():
            if not isinstance(subject, str) or not subject.strip() or not isinstance(registration, Mapping):
                raise ValueError("Worker registry entries must map subjects to registrations.")
            worker_id, operations = registration.get("worker_id"), registration.get("operations")
            if (
                not isinstance(worker_id, str) or not worker_id.strip()
                or not isinstance(operations, (set, frozenset, list, tuple))
                or not operations
                or any(not isinstance(item, str) or not item.strip() for item in operations)
            ):
                raise ValueError("Worker registration requires an ID and explicit operations.")
            registry[subject] = (worker_id, frozenset(operations))
        self._keys = dict(keys)
        self._issuer, self._audience = issuer, audience
        self._workers = registry
        self._is_revoked = is_revoked or (lambda _jti: False)
        self._clock = clock
        self._clock_skew = clock_skew_seconds
        self._max_lifetime = max_token_lifetime_seconds

    def resolve(self, bearer_token: str) -> AuthenticatedWorker | None:
        """Return a principal only for a valid, current, registered token."""
        try:
            if not isinstance(bearer_token, str) or len(bearer_token) > 8192:
                return None
            parts = bearer_token.split(".")
            if len(parts) != 3:
                return None
            header = _json_object(_decode_segment(parts[0]))
            claims = _json_object(_decode_segment(parts[1]))
            if header.get("alg") != "HS256" or header.get("typ") != "JWT":
                return None
            kid = header.get("kid")
            key = self._keys.get(kid) if isinstance(kid, str) else None
            if key is None:
                return None
            supplied = _decode_segment(parts[2])
            signing_input = (parts[0] + "." + parts[1]).encode("ascii")
            expected = hmac.new(key, signing_input, hashlib.sha256).digest()
            if not hmac.compare_digest(supplied, expected):
                return None
            issuer, subject, audience = claims.get("iss"), claims.get("sub"), claims.get("aud")
            audiences = [audience] if isinstance(audience, str) else audience
            if issuer != self._issuer or not isinstance(audiences, list) or self._audience not in audiences or not isinstance(subject, str):
                return None
            registration = self._workers.get(subject)
            if registration is None:
                return None
            issued_at, not_before, expires_at = (
                claims.get("iat"), claims.get("nbf", claims.get("iat")), claims.get("exp")
            )
            timestamps = (issued_at, not_before, expires_at)
            if any(
                isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) for value in timestamps
            ):
                return None
            now = self._clock()
            if (
                issued_at > now + self._clock_skew
                or not_before > now + self._clock_skew
                or expires_at <= now - self._clock_skew
                or expires_at <= issued_at
                or expires_at - issued_at > self._max_lifetime
            ):
                return None
            token_id = claims.get("jti")
            if not isinstance(token_id, str) or not token_id.strip() or self._is_revoked(token_id):
                return None
            worker_id, operations = registration
            return AuthenticatedWorker(
                issuer=self._issuer, subject=subject, audience=self._audience,
                worker_id=worker_id, operations=operations,
            )
        except Exception:
            # Malformed credentials and failed revocation dependencies fail closed.
            return None
