from __future__ import annotations

import hashlib
from contextlib import nullcontext

import pytest

from tessellatum_foundry.execution.gazette_route_http_driver import FoundryRouteApiClient
from tessellatum_foundry.execution.gazette_worker_process import (
    StaticWorkerPrincipalResolver,
    _assert_database_login,
    load_settings,
)


def valid_env():
    return {
        "FOUNDRY_DATABASE_URL": "postgresql://foundry_app:secret@db.example/foundry",
        "FOUNDRY_WORKER_DATABASE_URL": "postgresql://foundry_worker:secret@db.example/foundry",
        "FOUNDRY_APPLICATION_DB_ROLE": "foundry_app",
        "FOUNDRY_WORKER_DB_ROLE": "foundry_worker",
        "SUPABASE_URL": "https://project.supabase.co",
        "SUPABASE_SERVICE_ROLE_KEY": "s" * 48,
        "FOUNDRY_ARTIFACT_BUCKET": "foundry-private-artifacts",
        "ORS_API_KEY": "o" * 32,
        "FOUNDRY_WORKER_TOKEN": "w" * 48,
        "FOUNDRY_WORKER_ID": "gazette-worker-01",
    }


def test_settings_require_separate_worker_database_identity():
    env = valid_env()
    env.pop("FOUNDRY_WORKER_DATABASE_URL")
    with pytest.raises(ValueError, match="FOUNDRY_WORKER_DATABASE_URL"):
        load_settings(env)


def test_settings_require_distinct_restricted_database_role_names():
    env = valid_env()
    env["FOUNDRY_WORKER_DB_ROLE"] = env["FOUNDRY_APPLICATION_DB_ROLE"]
    with pytest.raises(ValueError, match="distinct restricted logins"):
        load_settings(env)

    env = valid_env()
    env["FOUNDRY_WORKER_DB_ROLE"] = "service_role"
    with pytest.raises(ValueError, match="distinct restricted logins"):
        load_settings(env)


def test_settings_keep_application_and_worker_database_urls_distinct():
    settings = load_settings(valid_env())
    assert settings.database_url != settings.worker_database_url
    assert "foundry_app" in settings.database_url
    assert "foundry_worker" in settings.worker_database_url


class _IdentityConnection:
    def __init__(self, role, *, superuser=False, worker_id="worker-a"):
        self.role = role
        self.superuser = superuser
        self.worker_id = worker_id

    def execute(self, _query):
        return self

    def fetchone(self):
        return {
            "session_user": self.role,
            "rolcanlogin": True,
            "rolinherit": True,
            "rolsuper": self.superuser,
            "rolbypassrls": False,
            "rolcreaterole": False,
            "rolcreatedb": False,
            "rolreplication": False,
            "principal_type": "worker",
            "worker_id": self.worker_id,
            "runtime_member": True,
            "reviewer_member": False,
            "reconciliation_member": False,
            "privileged_membership": False,
        }


class _IdentityPool:
    def __init__(self, role):
        self.role = role

    def connection(self):
        return nullcontext(_IdentityConnection(self.role))


def test_database_pool_must_authenticate_as_configured_login():
    _assert_database_login(
        _IdentityPool("foundry_worker"), "foundry_worker", "worker",
        expected_principal_type="worker", expected_worker_id="worker-a",
    )
    with pytest.raises(RuntimeError, match="does not match"):
        _assert_database_login(
            _IdentityPool("postgres"), "foundry_worker", "worker",
            expected_principal_type="worker", expected_worker_id="worker-a",
        )


def test_database_pool_must_match_mapped_worker_identity():
    pool = _IdentityPool("foundry_worker")
    pool.connection = lambda: nullcontext(_IdentityConnection("foundry_worker", worker_id="worker-b"))
    with pytest.raises(RuntimeError, match="mapped worker identity"):
        _assert_database_login(
            pool, "foundry_worker", "worker",
            expected_principal_type="worker", expected_worker_id="worker-a",
        )


def test_database_pool_rejects_privileged_login_flags():
    pool = _IdentityPool("foundry_worker")
    pool.connection = lambda: nullcontext(_IdentityConnection("foundry_worker", superuser=True))
    with pytest.raises(RuntimeError, match="restricted non-privileged"):
        _assert_database_login(
            pool, "foundry_worker", "worker",
            expected_principal_type="worker", expected_worker_id="worker-a",
        )


def test_settings_require_all_trusted_runtime_dependencies():
    env = valid_env()
    env.pop("SUPABASE_SERVICE_ROLE_KEY")
    with pytest.raises(ValueError, match="SUPABASE_SERVICE_ROLE_KEY"):
        load_settings(env)


def test_settings_accept_optional_reconciliation_signer_only_with_valid_secret():
    env = valid_env() | {
        "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_test_key_123456",
        "FOUNDRY_OPERATOR_USER_ID": "a0a0a0a0-1111-4222-8333-123456789abc",
        "FOUNDRY_TENANT_ID": "tessellatum-owner",
        "FOUNDRY_PROJECT_ID": "nairobi-gazette-pilot",
        "FOUNDRY_RECONCILIATION_ASSERTION_SECRET": "r" * 40,
    }
    settings = load_settings(env, require_operator=True)
    assert settings.reconciliation_assertion_secret == b"r" * 40
    assert settings.reconciliation_assertion_key_id == "reconciliation-v1"

    env["FOUNDRY_RECONCILIATION_ASSERTION_SECRET"] = "too-short"
    with pytest.raises(ValueError, match="at least 32 bytes"):
        load_settings(env, require_operator=True)


def test_database_login_checks_reconciliation_capability_membership_when_enabled():
    pool = _IdentityPool("foundry_worker")
    with pytest.raises(RuntimeError, match="reconciliation capability membership"):
        _assert_database_login(
            pool, "foundry_worker", "worker",
            expected_principal_type="worker", expected_worker_id="worker-a",
            expected_reconciliation_member=True,
        )


def test_settings_accept_existing_openrouteservice_environment_key_name():
    env = valid_env()
    existing_key = env.pop("ORS_API_KEY")
    env["OPENROUTESERVICE_API_KEY"] = existing_key
    settings = load_settings(env)
    assert settings.ors_api_key == existing_key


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


def test_operator_mode_requires_owner_identity_and_separate_loopback_ports():
    env = valid_env() | {
        "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_test_key_123456",
        "FOUNDRY_OPERATOR_USER_ID": "a0a0a0a0-1111-4222-8333-123456789abc",
        "FOUNDRY_TENANT_ID": "tessellatum-owner",
        "FOUNDRY_PROJECT_ID": "nairobi-gazette-pilot",
        "PORT": "10000",
    }
    settings = load_settings(env, require_operator=True)
    assert settings.operator_user_id == env["FOUNDRY_OPERATOR_USER_ID"]
    assert settings.tenant_id == "tessellatum-owner"
    assert settings.project_id == "nairobi-gazette-pilot"
    assert settings.public_port == 10000
    assert len({
        settings.gateway_port,
        settings.jobs_port,
        settings.artifacts_port,
        settings.reviews_port,
        settings.public_port,
    }) == 5


def test_operator_mode_fails_closed_when_owner_allowlist_is_missing():
    env = valid_env() | {
        "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_test_key_123456",
        "FOUNDRY_TENANT_ID": "tessellatum-owner",
        "FOUNDRY_PROJECT_ID": "nairobi-gazette-pilot",
    }
    with pytest.raises(ValueError, match="FOUNDRY_OPERATOR_USER_ID"):
        load_settings(env, require_operator=True)


def test_operator_mode_rejects_port_collisions():
    env = valid_env() | {
        "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_test_key_123456",
        "FOUNDRY_OPERATOR_USER_ID": "a0a0a0a0-1111-4222-8333-123456789abc",
        "FOUNDRY_TENANT_ID": "tessellatum-owner",
        "FOUNDRY_PROJECT_ID": "nairobi-gazette-pilot",
        "PORT": "8766",
    }
    with pytest.raises(ValueError, match="must be distinct"):
        load_settings(env, require_operator=True)
