from __future__ import annotations

import hashlib

import pytest

from tessellatum_foundry.execution.gazette_route_http_driver import FoundryRouteApiClient\nfrom tessellatum_foundry.execution.gazette_worker_process import (
    StaticWorkerPrincipalResolver,
    load_settings,
)


def valid_env():
    return {
        "FOUNDRY_DATABASE_URL": "postgresql://foundry:secret@db.example/foundry",
        "SUPABASE_URL": "https://project.supabase.co",
        "SUPABASE_SERVICE_ROLE_KEY": "s" * 48,
        "FOUNDRY_ARTIFACT_BUCKET": "foundry-private-artifacts",
        "ORS_API_KEY": "o" * 32,
        "FOUNDRY_WORKER_TOKEN": "w" * 48,
        "FOUNDRY_WORKER_ID": "gazette-worker-01",
    }


def test_settings_require_all_trusted_runtime_dependencies():
    env = valid_env()
    env.pop("SUPABASE_SERVICE_ROLE_KEY")
    with pytest.raises(ValueError, match="SUPABASE_SERVICE_ROLE_KEY"):
        load_settings(env)


def test_settings_bound_worker_pool_poll_and_port_configuration():
    env = valid_env()
    env["FOUNDRY_POSTGRES_POOL_MAX"] = "9"
    with pytest.raises(ValueError, match="FOUNDRY_POSTGRES_POOL_MAX"):
        load_settings(env)

    env = valid_env()
    env["FOUNDRY_WORKER_POLL_SECONDS"] = "0.01"
    with pytest.raises(ValueError, match="FOUNDRY_WORKER_POLL_SECONDS"):
        load_settings(env)


def test_worker_resolver_uses_constant_identity_and_operation_allowlist():
    token = "w" * 48
    resolver = StaticWorkerPrincipalResolver(token=token, worker_id="gazette-worker-01")
    principal = resolver.resolve(token)
    assert principal is not None
    assert principal.worker_id == "gazette-worker-01"
    assert principal.operations == frozenset({"gazette.route.reconstruct"})
    assert resolver.resolve("wrong-token") is None
    assert not hasattr(resolver, "_token")
    assert resolver._token_digest == hashlib.sha256(token.encode()).digest()


def test_worker_resolver_rejects_short_secret():
    with pytest.raises(ValueError):
        StaticWorkerPrincipalResolver(token="short", worker_id="worker")


def test_plain_http_is_allowed_only_for_explicit_loopback_gateway():
    token = "w" * 48
    with pytest.raises(ValueError):
        FoundryRouteApiClient("http://127.0.0.1:8765", token)
    client = FoundryRouteApiClient(
        "http://127.0.0.1:8765",
        token,
        allow_loopback_http=True,
    )
    assert client.base_url == "http://127.0.0.1:8765"
    with pytest.raises(ValueError):
        FoundryRouteApiClient(
            "http://gateway.internal:8765",
            token,
            allow_loopback_http=True,
        )
