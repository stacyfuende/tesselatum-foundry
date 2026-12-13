# ADR-058: Isolated worker-only HTTP gateway

- **Status:** Accepted (gateway receiver-side idempotency implemented; production composition pending)
- **Date:** 2026-12-13

## Context

The existing network route API is authenticated by a shared application service token. It is not a multi-tenant API and must not be silently repurposed as a machine-worker endpoint. Gazette route Jobs need a distinct boundary that verifies machine identity and the exact active Job claim before any stage code receives tenant-scoped storage.

## Decision

1. Provide a separate HTTP server factory for worker-only stage requests. It does not share the legacy API handler or accept the legacy service token as worker identity.
2. The route identifies only Job ID and allowlisted Gazette stage. Operation is fixed by the gateway to gazette.route.reconstruct.
3. Authentication uses the injected WorkerPrincipalResolver; authorization checks the worker's operation grant, live database claim, exact Job ID/worker/status, and durable next-stage checkpoint.
4. Tenant and project scope are derived from the Job record. Scope fields at any nesting depth in the request payload are rejected.
5. A tenant/project-bound ArtifactStore is created for each authorized request and passed with the trusted scope to an explicitly injected stage executor.
6. Request size, JSON shape, content type, method, output size and error disclosure are bounded. The gateway does not log request bodies or authorization headers.
7. The gateway requires a durable PostgreSQL stage-effect ledger. Its operation namespace is distinct from the worker-side pre-request ledger. It caches successful stage responses, rejects key reuse with a different request, reports concurrent execution, and quarantines ambiguous handler outcomes for reconciliation instead of replaying them.
8. The gateway does not provide a default executor, database connection factory, token issuer, signing keys, object-store credentials or deployment. It cannot start without all trusted dependencies.

## Idempotency semantics

The gateway records the authenticated tenant/project, fixed operation namespace, stage, trusted Job-derived idempotency key and canonical request through the existing stage-effect ledger. A repeated request with the same key and same payload receives the stored result without re-running the handler. A changed payload is a conflict; a live execution is reported as in progress; an expired or ambiguous execution requires reconciliation. The worker-side ledger uses a separate operation namespace so the two ledgers do not contend for the same row.

This is durable at-most-once dispatch after an ambiguous outcome, not exactly-once execution of arbitrary downstream providers. Stage handlers that call external providers must still use provider-supported idempotency keys or explicit reconciliation. Successful response caching protects the gateway handler from duplicate HTTP requests after a lost response.

## Remaining integration

Production worker credential verification, database connection pooling, object-store credentials, runtime-role RLS verification and deployment composition remain deployment tasks. The gateway is implemented as a server factory; this change does not configure or deploy a production service.
