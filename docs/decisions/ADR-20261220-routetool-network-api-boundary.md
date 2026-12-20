# ADR: RouteTool–Foundry network API boundary

- **Status:** Accepted — API implementation exists; product integration is gated on deployment and end-to-end verification
- **Date:** 2026-12-20
- **Decision owners:** Tessellatum
- **Scope:** RouteTool directions and Foundry network-routing capabilities

## Context

RouteTool currently calculates directions through its authenticated server-side directions proxy. That proxy validates the request, enforces a durable per-user quota, calls the configured routing provider, and returns route geometry to the application.

A proposed RouteTool integration branch introduces a client for `POST /v1/network/routes`, sends a FeatureCollection of stop points, expects a particular response envelope (route, legs, provenance, validation report and artifacts), and proposes persisting a route summary.

Foundry `main` already contains `src/tessellatum_foundry/api/network_route.py`, which implements `POST /v1/network/routes`, a single trusted-service bearer token, a 2 MiB request limit, bounded concurrency, Run/Artifact creation, provider provenance, validation evidence, and typed failure responses. The service has automated HTTP tests using an injected worker. Its request and response contract is also documented in `docs/guides/network-route-http-api.md`.

This is an implemented application-facing API, but it is not a production multi-tenant service. Its token authenticates the calling application as a whole; it does not identify individual RouteTool users or enforce user-level quotas. The deployment guide explicitly describes the Render Free configuration as a smoke test with ephemeral storage and no production suitability. Live provider availability and deployed end-to-end conformance remain unverified. The earlier statement that the endpoint itself was absent was incorrect.

## Decision

**Keep the existing Foundry API as the integration target, but do not enable RouteTool against it until the deployed service passes end-to-end verification and its operating boundary is acceptable.**

Until that gate is met:

1. RouteTool retains its existing server-side directions provider path.
2. RouteTool's Supabase authentication, coordinate validation, request-size limit, durable per-user quota, timeout and sanitised error handling remain authoritative.
3. Foundry credentials remain server-side. They must never be sent to the browser or stored in route records.
4. No migration is added solely to persist speculative Foundry response fields.
5. RouteTool does not claim that a route has passed Foundry validation unless the response is produced by a verified Foundry service and includes independently checkable validation evidence.
6. The existing experimental RouteTool adapter remains isolated from the production path until it is reconciled with the API contract and the newer RouteTool directions proxy.

## Required Foundry deliverables before integration

Foundry must provide all of the following:

- A versioned HTTPS deployment of the existing `POST /v1/network/routes` API behind an appropriate ingress. The current Render Free Blueprint is for smoke testing only.
- Confirmed request/response contract compatibility with the RouteTool adapter, including the FeatureCollection, profile/objective fields, Run ID, route, legs, provenance, validation report and artifact references.
- A service-token rotation and storage procedure; the token remains server-only in both systems.
- A decision on tenant isolation. For the current single-service-token design, RouteTool must authenticate users and enforce its durable per-user quota before calling Foundry. Foundry must not be exposed as a public multi-tenant endpoint.
- Persistent storage, backups/restore, monitoring, ingress rate limits, request timeouts and resource limits before any customer data or production traffic.
- Deployed end-to-end tests for successful requests, invalid inputs, provider failures/timeouts, failed validation, authentication failure, and retryability semantics.
- An explicit provider-usage and operating-cost decision before any live external provider call.

The documented contract should remain derived from the actual Foundry implementation and tests.

## RouteTool integration requirements after the gate

When the Foundry API is ready:

1. Add a server-only Foundry adapter behind the existing directions proxy.
2. Preserve RouteTool's authentication, durable quota and request validation before calling Foundry. Do not introduce a second competing quota mechanism without an explicit capacity design.
3. Keep provider selection server-side and explicit. Do not silently fall back from a failed Foundry request to another provider; fallback could change route semantics and provenance.
4. Validate returned geometry and leg metrics before exposing them to the workspace.
5. Persist only stable, versioned summary fields that are covered by an approved database migration. Keep detailed Run and Artifact evidence in Foundry and reference it by stable identifiers where appropriate.
6. Add contract tests for success, invalid geometry, missing validation evidence, provider errors, timeouts, authentication failures and quota responses.
7. Enable the integration only in a controlled Preview environment after end-to-end verification.

## Consequences

- RouteTool remains usable while Foundry's remote API is completed.
- Foundry remains the reusable spatial computation and execution foundation; RouteTool remains the customer-facing route workflow.
- The boundary prevents RouteTool from treating a tested local HTTP service as a production-ready hosted service.
- RouteTool can integrate against an existing contract after its adapter is reconciled with the implementation; it does not need to wait for a newly invented endpoint.
- No production migration, deployment, provider call or credential change is authorised by this decision.

## Revisit condition

Revisit this decision when the Foundry service is deployed with an approved operating model and a passing end-to-end test, and when RouteTool's adapter has been reconciled with the documented API contract. This ADR records the current implementation and the remaining production gates.
