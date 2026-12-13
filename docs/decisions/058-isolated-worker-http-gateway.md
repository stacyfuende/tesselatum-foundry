# ADR-058: Isolated worker-only HTTP gateway

- **Status:** Accepted (gateway implemented; production composition pending)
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
7. The gateway does not provide a default executor, database connection factory, token issuer, signing keys, object-store credentials or deployment. It cannot start without all trusted dependencies.

## Remaining integration

The existing HttpGazetteRouteStageDriver still calls the legacy route API using its service token. Migrating those GIS stage operations requires tenant-aware Run/Recipe/definition persistence, per-request Foundry composition, a verified Artifact reader for source references, and a production object-store adapter. The new gateway is a separate authorization boundary and does not claim that migration is complete.
