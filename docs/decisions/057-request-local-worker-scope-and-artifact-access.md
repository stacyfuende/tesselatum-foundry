# ADR-057: Request-local worker scope and Artifact access

- **Status:** Accepted (authorization composition helper implemented; HTTP integration pending)
- **Date:** 2026-12-13

## Decision

The worker API composition must authorize each stage in this order:

1. Verify a short-lived workload credential and resolve its server-registered worker identity.
2. Resolve the active Job using only Job ID and authenticated worker ID. PostgreSQL verifies running state and a non-expired lease.
3. Check the Job operation and exact durable next stage against the worker's operation grant.
4. Derive tenant and project exclusively from the returned Job row.
5. Reject tenant/project scope fields in the request body.
6. Construct a request-local TenantScopedArtifactStore using the derived scope. Never share a scope-bound store between requests or tenants.

The helper returns an authorized stage scope and the bound ArtifactStore together, reducing the risk that downstream code accidentally uses a global or differently scoped store.

## Integration boundary

This helper is not mounted in the HTTP server. Existing route endpoints still use the single service token and filesystem-backed LocalFoundry. The next integration must provide a request-local Foundry/service composition, durable Run/definition persistence, and a worker-only endpoint namespace before any multi-tenant claim is justified.
