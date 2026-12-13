# ADR-054: Authenticated worker-to-API Job stage boundary

- **Status:** Accepted (contract implemented; deployment adapter and route mounting pending)
- **Date:** 2026-12-13

## Context

The durable Gazette worker claims Jobs from PostgreSQL and calls the route API with a service credential. The Job and stage-effect ledgers prevent duplicate worker-side effects, but the receiving API does not yet know which registered worker is calling, which Job it owns, or which stage that Job is currently authorized to execute. A shared service token alone cannot establish tenant/project scope.

## Decision

1. Internal worker credentials are distinct from user/application credentials. A deployment-owned resolver validates issuer, audience, expiry, revocation, and worker registration before returning an `AuthenticatedWorker`.
2. Worker authority is operation-scoped. The first allowlisted operation is `gazette.route.reconstruct`; credentials cannot request arbitrary capabilities.
3. The receiving API resolves the Job by `job_id` and authenticated `worker_id` using a PostgreSQL query that requires status `running` and a non-expired lease. No tenant or project identifiers are accepted from the worker request.
4. The receiving API verifies that the claimed Job operation and durable `checkpoint.next_stage` match the requested operation and stage. The first stage is `route_candidate` when no checkpoint stage exists.
5. Tenant/project scope and the stage-effect idempotency key are derived from the database Job row. The caller cannot choose either.
6. Every mutating Gazette stage endpoint must invoke this authorization boundary before reading or mutating Artifacts. The existing service-token route endpoints remain non-production for multi-tenant worker execution until that integration is complete.
7. The worker resolver must be backed by a deployment credential system (for example, short-lived signed workload tokens or mTLS identity), not a static token embedded in the repository.

## Consequences

- A valid worker identity is insufficient by itself: it must also own a live Job lease and request the exact next stage.
- A worker cannot change tenant/project scope by editing JSON.
- Lease expiry or reassignment immediately invalidates further stage calls.
- The contract can be tested independently from the deployment identity provider.
- This ADR does not claim that the route API is now protected: mounting the authorizer on all mutating Gazette endpoints, durable multi-tenant Artifact storage, and trusted identity-provider configuration remain required before enabling a production worker.

## Security invariants

- Fail closed on missing/invalid worker credentials.
- Do not accept tenant/project IDs in worker stage request bodies.
- Do not trust a worker-supplied worker ID.
- Do not authorize a stage using only a previously cached Job snapshot.
- Never interpret an Artifact ID as proof of tenant ownership without checking its immutable metadata and lineage.
