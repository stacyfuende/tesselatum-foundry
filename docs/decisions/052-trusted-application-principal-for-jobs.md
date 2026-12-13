# ADR-052: Resolve Job ownership from trusted application identity

- Status: Accepted; injectable HTTP boundary implemented, host identity adapter remains external
- Date: 2026-12-13

## Context

ADR-051 requires tenant/project ownership checks for Job submission, reads, cancellation, event history, and idempotency. The existing network-route HTTP boundary authenticates one service-wide bearer token. That credential proves that a caller is an authorized application service; it does not identify the end user, establish tenant membership, or authorize access to a project.

The Job repository correctly scopes operations by tenant and project IDs, but accepting those IDs from an arbitrary HTTP request would let a caller choose the scope they are asking Foundry to authorize. A database predicate is not an authorization system unless its scope comes from a trusted identity decision.

Foundry may be called by a host application with its own identity provider and membership model. The HTTP control plane should not hard-code one host's token format or duplicate its user/project authorization database.

## Decision

1. Introduce an explicit authenticated application principal at the Foundry HTTP boundary. Its minimum identity fields are:
   - stable subject ID issued by the trusted identity provider;
   - tenant ID;
   - project ID;
   - issuer/audience or equivalent authenticated-client context;
   - granted actions/scopes needed for the requested operation.
2. A trusted application identity adapter must validate the upstream credential (signature or introspection, issuer, audience, expiry, and relevant token constraints) and resolve tenant/project membership using authoritative server-side membership data. User-editable profile metadata and request-body values are not authorization evidence.
3. The adapter is injected into the API composition root. Route handlers receive a resolved principal, not raw claims. The resolver fails closed when credentials are absent, invalid, expired, ambiguous, or lack the required membership/action.
4. The existing service-wide bearer token remains a service-authentication mechanism only. It must not be reinterpreted as an end-user identity and must not authorize tenant-scoped Job access by itself.
5. Job submit, get, event-list, cancellation, and idempotency operations derive tenant/project scope exclusively from the resolved principal. Tenant/project IDs supplied in request bodies, query parameters, or untrusted headers are rejected or ignored; they never override the principal.
6. Workers use a separate machine identity and lease ownership contract. A worker identity is not a user principal and cannot be supplied by a browser caller.
7. The trusted host remains responsible for deciding which users belong to which projects and which roles/actions they hold. Foundry enforces the resolved scope on every Job operation and records the authenticated subject as the requester/audit actor.
8. Until an identity adapter and its issuer/audience/membership configuration are implemented and tested, Job HTTP endpoints remain unavailable. The PostgreSQL repository may be used by trusted internal code and integration tests, but must not be exposed through the current service-token-only API.

## Consequences

- Tenant/project authorization has one explicit trust boundary and cannot be spoofed by changing JSON fields.
- Foundry remains compatible with different trusted host identity providers.
- The host application must provide a verifiable identity and authoritative project-membership lookup; a service token alone is insufficient.
- API tests must cover invalid/expired credentials, wrong issuer/audience, missing membership, cross-tenant and cross-project reads, and attempts to override scope in request data.
- The current local filesystem-backed API remains a development boundary; production Job HTTP access also requires PostgreSQL repository wiring, TLS ingress, rate limiting, and secret management.
- No live database migration or deployment is authorized by this decision.

## Alternatives considered

- Trust tenant/project IDs in request JSON or headers: rejected because callers can choose another scope.
- Treat the shared service bearer token as a user identity: rejected because it identifies only the calling service.
- Hard-code a particular identity provider or duplicate its membership database inside Foundry: deferred; the host owns user and project authorization.
- Accept unsigned identity headers from a reverse proxy: rejected unless a separately authenticated and explicitly trusted proxy contract is implemented.
