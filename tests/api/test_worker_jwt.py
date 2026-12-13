from __future__ import annotations

import base64
import hashlib
import hmac
import json

import pytest

from tessellatum_foundry.api.worker_jwt import HmacWorkerPrincipalResolver

KEY = b"test-signing-key-that-is-at-least-32-bytes-long"
NOW = 1_800_000_000


def token(*, claims=None, header=None, key=KEY):
    jwt_header = {"alg": "HS256", "typ": "JWT", "kid": "current", **(header or {})}
    jwt_claims = {
        "iss": "https://identity.example.test/", "aud": "foundry-internal-api",
        "sub": "gazette-worker-subject", "iat": NOW, "nbf": NOW,
        "exp": NOW + 300, "jti": "token-123", **(claims or {}),
    }
    def encode(value):
        raw = json.dumps(value, separators=(",", ":"), sort_keys=True).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    first, second = encode(jwt_header), encode(jwt_claims)
    signing_input = f"{first}.{second}".encode()
    signature = hmac.new(key, signing_input, hashlib.sha256).digest()
    third = base64.urlsafe_b64encode(signature).rstrip(b"=").decode()
    return f"{first}.{second}.{third}"


def resolver(*, revoked=None):
    return HmacWorkerPrincipalResolver(
        keys={"current": KEY}, issuer="https://identity.example.test/",
        audience="foundry-internal-api",
        workers={"gazette-worker-subject": {
            "worker_id": "worker-01", "operations": {"gazette.route.reconstruct"}
        }},
        is_revoked=revoked, clock=lambda: NOW,
    )


def test_valid_signed_token_resolves_only_server_registered_worker():
    principal = resolver().resolve(token())
    assert principal is not None
    assert principal.worker_id == "worker-01"
    assert principal.operations == frozenset({"gazette.route.reconstruct"})
    assert principal.subject == "gazette-worker-subject"


@pytest.mark.parametrize("claims", [
    {"iss": "https://attacker.example/"}, {"aud": "other-service"},
    {"sub": "unregistered-worker"}, {"exp": NOW},
    {"iat": NOW + 60, "exp": NOW + 300}, {"nbf": NOW + 60},
    {"exp": NOW + 7200}, {"jti": ""},
])
def test_invalid_claims_fail_closed(claims):
    assert resolver().resolve(token(claims=claims)) is None


def test_tampered_signature_unknown_key_and_wrong_algorithm_fail_closed():
    parts = token().split(".")
    tampered = parts[0] + "." + parts[1] + "." + (
        ("A" if parts[2][0] != "A" else "B") + parts[2][1:]
    )
    assert resolver().resolve(tampered) is None
    assert resolver().resolve(token(header={"kid": "unknown"})) is None
    assert resolver().resolve(token(header={"alg": "none"})) is None


def test_revoked_token_and_revocation_service_failure_fail_closed():
    assert resolver(revoked=lambda jti: jti == "token-123").resolve(token()) is None
    def unavailable(_jti):
        raise RuntimeError("revocation store unavailable")
    assert resolver(revoked=unavailable).resolve(token()) is None


def test_audience_array_is_supported_but_grants_still_come_from_registry():
    principal = resolver().resolve(token(claims={"aud": ["other", "foundry-internal-api"]}))
    assert principal is not None
    assert principal.operations == frozenset({"gazette.route.reconstruct"})


def test_resolver_requires_strong_keys_and_explicit_registry():
    with pytest.raises(ValueError):
        HmacWorkerPrincipalResolver(
            keys={"weak": b"short"}, issuer="issuer", audience="audience",
            workers={"subject": {"worker_id": "worker", "operations": {"op"}}},
        )
    with pytest.raises(ValueError):
        HmacWorkerPrincipalResolver(
            keys={"key": KEY}, issuer="issuer", audience="audience", workers={},
        )
