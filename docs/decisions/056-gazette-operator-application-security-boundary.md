# Decision 056: Gazette operator application security and host boundary

## Status

Proposed implementation boundary for the Gazette operator workspace. This decision does not authorize production deployment, database provisioning, migrations, or paid services.

## Context

Foundry currently exposes independently constructed HTTP servers for Jobs, Artifact content, and review decisions. Each boundary accepts a bearer credential and delegates validation and tenant/project membership to an injected `PrincipalResolver`. The static `viewer/` is a read-only Recipe DAG inspector; it is not an operator application.

The review workflow now persists each decision as an immutable Artifact. A later decision must carry both the original queue reference and the latest decision Artifact reference. The operator client must serialize decisions for a queue and advance its local head only after the server confirms the newly written Artifact. The API currently permits concurrent branches from one prior head; the UI must not imply global single-head enforcement.

## Decision

Build a same-origin operator application with a backend-for-frontend (BFF) boundary. The browser must never receive a Foundry service token, database credential, object-store credential, or long-lived API bearer token.

1. **Browser session:** use an OIDC authorization-code flow with PKCE at the application boundary. Establish a short-lived, server-managed session in a Secure, HttpOnly, SameSite cookie. Protect state-changing requests against CSRF and validate Origin/Host. Do not store session or bearer credentials in localStorage, sessionStorage, URL parameters, or browser-visible configuration.
2. **Identity adapter:** implement the existing `PrincipalResolver` contract behind the BFF. Validate issuer, audience, signature/JWKS, expiry and relevant claims; resolve tenant/project membership and allowed actions from trusted server-side policy. Do not accept tenant, project, reviewer, or action scope from browser payloads.
3. **Same-origin API:** expose one application origin for the UI and `/api/v1` routes. The BFF forwards verified identity to the Jobs, Artifact and review-decision boundaries over a private network or in-process composition. Do not enable permissive wildcard CORS. Do not expose the internal service ports publicly.
4. **Runtime composition:** first extract reusable request handlers/application services from the three `ThreadingHTTPServer` factories, or provide a tested internal reverse-proxy composition. Do not launch three independent public listeners as the operator application. Preserve the existing independently testable boundaries while making the externally exposed surface one origin.
5. **Review chain:** for each queue, keep the immutable original queue ref and current decision Artifact ref. Submit one decision at a time. Only update the current head after a successful response; on timeout, reload the Job/Artifact state before retrying. Display decision history and lineage. Do not claim concurrent-writer protection until the API enforces compare-and-swap or an equivalent head lock.
6. **Read paths:** Jobs list/detail/events and Artifact content remain tenant/project scoped and no-store. Verify Artifact checksum and expected role before rendering. Render source text and rationale as text, not HTML. Never execute Artifact content.
7. **Write paths:** create/resume Job and road/place decisions require explicit server-derived actions. Use idempotency keys for Job creation. Decision retry idempotency is a separate API requirement; until implemented, the UI must reconcile after ambiguous network failures rather than blindly resubmit.
8. **UI scope:** mobile-first queue with Job status/events, stage progress, source/evidence inspection, per-direction road review, place identity selection, separate anchor approval and snap distance, immutable decision history, resume action, reconstruction/validation/report outputs. Show unresolved instructions and missing Gazette text as unresolved; never invent route stages.
9. **Operational safeguards:** health/readiness endpoints must not disclose secrets or infrastructure internals. Bound request sizes/concurrency, use structured redacted logs, rate-limit authentication and writes, and keep audit metadata. Keep all providers injectable for local tests.

## Identity-provider choice

For the RouteTool/Gazette pilot, use the existing RouteTool Supabase Auth project.
`SupabaseAuthPrincipalResolver` verifies each bearer token against that
project's Auth `GET /auth/v1/user` endpoint, then allows only the exact
server-configured owner UUID. It ignores `user_metadata` and all client-supplied
tenant/project claims. The pilot's tenant and project IDs and allowed actions
are server configuration, not JWT custom claims.

Required server-side configuration:

- `SUPABASE_URL`
- `SUPABASE_PUBLISHABLE_KEY` (the existing anon key is compatible)
- `FOUNDRY_OPERATOR_USER_ID` (the owner UUID from Supabase Auth)
- `FOUNDRY_TENANT_ID`
- `FOUNDRY_PROJECT_ID`

The resolver grants only Jobs create/read, Artifact read and Gazette review
submit actions. It is owner-only and intentionally does not implement team
membership. Adding other users requires a separate authoritative membership
store and a reviewed authorization policy; do not widen the allowlist by
reading `user_metadata`.

The Next.js application remains the browser-facing BFF and must forward the
verified user's access token server-side. The browser never receives Foundry
service credentials. Do not ship a pretend login screen or a browser field for
pasting bearer tokens.

## Persistence and hosting prerequisites

A production runtime still needs a selected PostgreSQL connection/role/TLS configuration, durable object-store adapter, secret management, identity/JWKS configuration, ingress/TLS and operational monitoring. The existing Render service is a route API smoke test only and is not this application. No production database schema should be installed into the existing Supabase project without a separately reviewed isolation and migration plan.

## Consequences

- The operator UI can be developed and tested against fake/local adapters without exposing credentials.
- A real sign-in and live Job list cannot be honestly demonstrated until OIDC and durable runtime dependencies are configured.
- The first deliverable should be the secure application boundary and contract tests, followed by the mobile review UI.
- Existing APIs remain independently testable; this decision does not authorize public exposure of their current ports.
