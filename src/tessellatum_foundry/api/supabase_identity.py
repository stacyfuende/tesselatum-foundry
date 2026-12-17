"""Supabase Auth-backed owner-only PrincipalResolver for the Gazette operator APIs.

The resolver asks the configured Supabase Auth server to verify each access
token, then applies a server-side owner allowlist and fixed project scope.
It never reads user_metadata or accepts scope/action claims from the browser.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from typing import Any

from tessellatum_foundry.api.identity import AuthenticatedPrincipal


class SupabaseIdentityProviderError(RuntimeError):
    """Supabase Auth could not verify a token because the provider is unavailable."""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a user's bearer token to a redirected host.
        return None


def _open_auth_request(request: Request, timeout: float):
    return build_opener(_NoRedirectHandler()).open(request, timeout=timeout)


class SupabaseAuthPrincipalResolver:
    """Resolve one configured Supabase user into a private Foundry project scope.

    This adapter is intentionally owner-only. A valid user who is not the
    configured owner receives no principal. Tenant, project and allowed
    actions are fixed by server configuration, never by JWT user metadata or
    request payloads. Multi-user membership needs a separate trusted policy.
    """

    _ACTIONS = frozenset({
        "jobs:create",
        "jobs:read",
        "artifacts:read",
        "gazette.review.submit",
        "gazette.reconciliation.resolve",
    })

    def __init__(
        self,
        *,
        supabase_url: str,
        publishable_key: str,
        owner_user_id: str,
        tenant_id: str,
        project_id: str,
        timeout: float = 5.0,
    ) -> None:
        parsed = urlsplit(supabase_url) if isinstance(supabase_url, str) else None
        if (
            parsed is None or parsed.scheme != "https" or not parsed.hostname
            or parsed.username or parsed.password or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment
        ):
            raise ValueError("Supabase Auth URL must be a clean HTTPS project origin.")
        if not isinstance(publishable_key, str) or len(publishable_key) < 16:
            raise ValueError("A Supabase publishable/anon API key is required.")
        try:
            normalized_owner_id = str(uuid.UUID(owner_user_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("FOUNDRY_OPERATOR_USER_ID must be a valid UUID.") from None
        for name, value in (("tenant_id", tenant_id), ("project_id", project_id)):
            if not isinstance(value, str) or not value.strip() or len(value) > 255:
                raise ValueError(f"{name} must be a non-empty value of at most 255 characters.")
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not 1 <= timeout <= 15:
            raise ValueError("Supabase Auth timeout must be between 1 and 15 seconds.")

        self._base = parsed.scheme + "://" + parsed.netloc
        self._publishable_key = publishable_key
        self._owner_user_id = normalized_owner_id
        self._tenant_id = tenant_id
        self._project_id = project_id
        self._timeout = float(timeout)
        self._issuer = self._base + "/auth/v1"

    def resolve(self, bearer_token: str) -> AuthenticatedPrincipal | None:
        if (
            not isinstance(bearer_token, str)
            or not bearer_token
            or len(bearer_token) > 8192
            or any(character.isspace() for character in bearer_token)
        ):
            return None

        request = Request(
            self._base + "/auth/v1/user",
            method="GET",
            headers={
                "apikey": self._publishable_key,
                "Authorization": "Bearer " + bearer_token,
                "Accept": "application/json",
                "Cache-Control": "no-store",
            },
        )
        try:
            with _open_auth_request(request, self._timeout) as response:
                payload = response.read(64 * 1024 + 1)
        except HTTPError as error:
            if error.code in {400, 401, 403, 404}:
                return None
            raise SupabaseIdentityProviderError(
                f"Supabase Auth verification failed with HTTP {error.code}."
            ) from None
        except (URLError, TimeoutError, OSError) as error:
            raise SupabaseIdentityProviderError(
                f"Supabase Auth verification failed ({type(error).__name__})."
            ) from None

        if len(payload) > 64 * 1024:
            raise SupabaseIdentityProviderError("Supabase Auth user response exceeded its size limit.")
        try:
            user: Any = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SupabaseIdentityProviderError("Supabase Auth returned invalid user data.") from None
        if not isinstance(user, Mapping):
            raise SupabaseIdentityProviderError("Supabase Auth returned an invalid user record.")
        try:
            subject = str(uuid.UUID(user.get("id", "")))
        except (ValueError, TypeError, AttributeError):
            return None
        if subject != self._owner_user_id:
            return None

        return AuthenticatedPrincipal(
            issuer=self._issuer,
            subject=subject,
            audience="authenticated",
            tenant_id=self._tenant_id,
            project_id=self._project_id,
            actions=self._ACTIONS,
        )
