import pytest

from tessellatum_foundry.api.identity import (
    AuthenticatedPrincipal,
    AuthenticationError,
    AuthorizationError,
    reject_untrusted_scope,
    resolve_principal,
)


class FakePrincipalResolver:
    def __init__(self, principal):
        self.principal = principal
        self.received_token = None

    def resolve(self, bearer_token):
        self.received_token = bearer_token
        return self.principal


def principal(*, actions=frozenset({"jobs:create", "jobs:read"})):
    return AuthenticatedPrincipal(
        issuer="https://identity.example.test/",
        subject="user-123",
        audience="foundry-api",
        tenant_id="tenant-a",
        project_id="project-a",
        actions=actions,
    )


def test_resolve_principal_uses_verified_adapter_and_required_action():
    resolver = FakePrincipalResolver(principal())

    resolved = resolve_principal(
        resolver, "Bearer opaque-host-token", action="jobs:create"
    )

    assert resolved.subject == "user-123"
    assert resolver.received_token == "opaque-host-token"


@pytest.mark.parametrize(
    "header",
    [None, "", "Basic token", "Bearer", "Bearer  token", "Bearer token "],
)
def test_resolve_principal_rejects_invalid_authorization_header(header):
    with pytest.raises(AuthenticationError):
        resolve_principal(FakePrincipalResolver(principal()), header, action="jobs:read")


def test_resolve_principal_fails_closed_for_unknown_or_expired_token():
    with pytest.raises(AuthenticationError):
        resolve_principal(FakePrincipalResolver(None), "Bearer invalid", action="jobs:read")


def test_resolve_principal_rejects_missing_action():
    resolver = FakePrincipalResolver(principal(actions=frozenset({"jobs:read"})))

    with pytest.raises(AuthorizationError):
        resolve_principal(resolver, "Bearer token", action="jobs:create")


def test_request_cannot_override_authenticated_tenant_or_project():
    trusted = principal()

    reject_untrusted_scope(
        {"operation": "gazette.route.reconstruct", "tenant_id": "tenant-a"},
        trusted,
    )
    with pytest.raises(AuthorizationError):
        reject_untrusted_scope({"tenant_id": "tenant-b"}, trusted)
    with pytest.raises(AuthorizationError):
        reject_untrusted_scope({"project_id": "project-b"}, trusted)


def test_principal_requires_stable_identity_and_explicit_actions():
    with pytest.raises(ValueError):
        AuthenticatedPrincipal(
            issuer="issuer",
            subject="",
            audience="foundry",
            tenant_id="tenant-a",
            project_id="project-a",
            actions=frozenset({"jobs:read"}),
        )
    with pytest.raises(ValueError):
        AuthenticatedPrincipal(
            issuer="issuer",
            subject="user",
            audience="foundry",
            tenant_id="tenant-a",
            project_id="project-a",
            actions=frozenset(),
        )
