"""Trusted application identity contract for tenant-scoped API operations.

This module deliberately does not implement JWT parsing or token introspection.
A host-owned adapter must validate the credential and resolve authoritative
tenant/project membership before returning an AuthenticatedPrincipal.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class AuthenticationError(PermissionError):
    """The request has no valid trusted application identity."""


class AuthorizationError(PermissionError):
    """The authenticated principal lacks the requested project authority."""


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    """Identity and project scope established by a trusted identity adapter."""

    issuer: str
    subject: str
    audience: str
    tenant_id: str
    project_id: str
    actions: frozenset[str]

    def __post_init__(self) -> None:
        for field_name in ("issuer", "subject", "audience", "tenant_id", "project_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Principal {field_name} must be a non-empty string.")
        if not isinstance(self.actions, frozenset) or not self.actions:
            raise ValueError("Principal actions must be a non-empty frozenset.")
        if any(not isinstance(action, str) or not action.strip() for action in self.actions):
            raise ValueError("Principal actions must contain non-empty strings.")


class PrincipalResolver(Protocol):
    """Host adapter that validates a credential and resolves project membership."""

    def resolve(self, bearer_token: str) -> AuthenticatedPrincipal | None:
        """Return a verified principal, or None for invalid/unrecognized credentials."""
        ...


def bearer_token_from_header(authorization: str | None) -> str:
    """Extract a bearer credential without logging or interpreting its contents."""
    if not isinstance(authorization, str):
        raise AuthenticationError("A bearer credential is required.")
    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise AuthenticationError("A valid bearer credential is required.")
    if token.strip() != token or any(character.isspace() for character in token):
        raise AuthenticationError("A valid bearer credential is required.")
    return token


def resolve_principal(
    resolver: PrincipalResolver, authorization: str | None, *, action: str
) -> AuthenticatedPrincipal:
    """Resolve a trusted principal and require one explicit action."""
    if not isinstance(action, str) or not action.strip():
        raise ValueError("An authorization action is required.")
    token = bearer_token_from_header(authorization)
    principal = resolver.resolve(token)
    if principal is None:
        raise AuthenticationError("The bearer credential is invalid or expired.")
    if not isinstance(principal, AuthenticatedPrincipal):
        raise AuthenticationError("The identity adapter returned an invalid principal.")
    if action not in principal.actions:
        raise AuthorizationError("The principal is not authorized for this operation.")
    return principal


def reject_untrusted_scope(
    payload: dict[str, object], principal: AuthenticatedPrincipal
) -> None:
    """Reject caller-supplied tenant/project scope that conflicts with trusted identity."""
    if not isinstance(payload, dict):
        raise ValueError("Request payload must be an object.")
    supplied_tenant = payload.get("tenant_id")
    supplied_project = payload.get("project_id")
    if supplied_tenant is not None and supplied_tenant != principal.tenant_id:
        raise AuthorizationError("Request tenant scope does not match authenticated identity.")
    if supplied_project is not None and supplied_project != principal.project_id:
        raise AuthorizationError("Request project scope does not match authenticated identity.")
