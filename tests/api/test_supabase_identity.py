from __future__ import annotations

import json
from io import BytesIO
from urllib.error import HTTPError
from unittest.mock import patch

import pytest

from tessellatum_foundry.api.supabase_identity import (
    SupabaseAuthPrincipalResolver,
    SupabaseIdentityProviderError,
)


OWNER = "a0a0a0a0-1111-4222-8333-123456789abc"
OTHER = "b0b0b0b0-1111-4222-8333-123456789abc"


class Response:
    def __init__(self, payload: bytes):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size: int = -1):
        return self.payload if size < 0 else self.payload[:size]


def resolver():
    return SupabaseAuthPrincipalResolver(
        supabase_url="https://project.supabase.co",
        publishable_key="sb_publishable_test_key_123456",
        owner_user_id=OWNER,
        tenant_id="tessellatum-owner",
        project_id="nairobi-gazette-pilot",
    )


def test_verified_owner_resolves_to_server_configured_scope_and_actions():
    response = Response(json.dumps({
        "id": OWNER,
        "user_metadata": {"tenant_id": "attacker-tenant", "role": "admin"},
        "app_metadata": {"tenant_id": "untrusted-token-tenant"},
    }).encode())
    with patch(
        "tessellatum_foundry.api.supabase_identity._open_auth_request",
        return_value=response,
    ) as open_request:
        principal = resolver().resolve("verified-access-token")

    assert principal is not None
    assert principal.subject == OWNER
    assert principal.tenant_id == "tessellatum-owner"
    assert principal.project_id == "nairobi-gazette-pilot"
    assert principal.actions == frozenset({
        "jobs:create", "jobs:read", "artifacts:read", "gazette.review.submit",
        "gazette.reconciliation.resolve",
    })
    request = open_request.call_args.args[0]
    assert request.full_url == "https://project.supabase.co/auth/v1/user"
    assert request.get_header("Authorization") == "Bearer verified-access-token"
    assert request.get_header("Apikey") == "sb_publishable_test_key_123456"


def test_valid_non_owner_cannot_obtain_a_principal_even_with_admin_metadata():
    response = Response(json.dumps({
        "id": OTHER,
        "user_metadata": {"role": "admin", "tenant_id": "tessellatum-owner"},
    }).encode())
    with patch(
        "tessellatum_foundry.api.supabase_identity._open_auth_request",
        return_value=response,
    ):
        assert resolver().resolve("valid-but-not-owner") is None


def test_invalid_or_expired_access_token_returns_no_principal():
    unauthorized = HTTPError(
        "https://project.supabase.co/auth/v1/user",
        401,
        "Unauthorized",
        {},
        BytesIO(b"invalid token"),
    )
    with patch(
        "tessellatum_foundry.api.supabase_identity._open_auth_request",
        side_effect=unauthorized,
    ):
        assert resolver().resolve("expired-token") is None


def test_auth_provider_outage_is_not_misreported_as_invalid_identity():
    unavailable = HTTPError(
        "https://project.supabase.co/auth/v1/user",
        503,
        "Unavailable",
        {},
        BytesIO(b"upstream unavailable"),
    )
    with patch(
        "tessellatum_foundry.api.supabase_identity._open_auth_request",
        side_effect=unavailable,
    ):
        with pytest.raises(SupabaseIdentityProviderError, match="HTTP 503"):
            resolver().resolve("valid-token")


def test_identity_configuration_requires_https_and_a_valid_owner_uuid():
    with pytest.raises(ValueError):
        SupabaseAuthPrincipalResolver(
            supabase_url="http://project.supabase.co",
            publishable_key="sb_publishable_test_key_123456",
            owner_user_id=OWNER,
            tenant_id="tenant",
            project_id="project",
        )
    with pytest.raises(ValueError):
        SupabaseAuthPrincipalResolver(
            supabase_url="https://project.supabase.co",
            publishable_key="sb_publishable_test_key_123456",
            owner_user_id="not-a-uuid",
            tenant_id="tenant",
            project_id="project",
        )


def test_invalid_or_oversized_bearer_is_rejected_without_network_access():
    with patch("tessellatum_foundry.api.supabase_identity._open_auth_request") as open_request:
        assert resolver().resolve("bad token") is None
        assert resolver().resolve("x" * 8193) is None
        open_request.assert_not_called()
