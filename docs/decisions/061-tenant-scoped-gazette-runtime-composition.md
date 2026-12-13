# ADR-061: Tenant-scoped execution composition for internal Gazette workers

- Status: Proposed
- Date: 2026-12-13
- Decision owners: Tessellatum Foundry

## Context

The isolated worker gateway authenticates a machine credential, resolves the active Job claim, and derives tenant/project scope from the durable Job row. Before this decision, its stage executor was an arbitrary injected callback and the Gazette worker factory still used the legacy service-token GIS API client. The tenant-scoped Artifact, Run and Definition repositories also existed as separate adapters and were not composed into one execution facade.

## Decision

Provide a trusted composition helper that constructs one `LocalFoundry` facade per authenticated worker stage:

- Artifact access is the `TenantScopedArtifactStore` created by the gateway authorizer.
- Run persistence is `PostgresRunRepository`, constructed from the same authenticated tenant/project scope.
- Geo-Cell and Recipe definition persistence is `PostgresDefinitionStore`, constructed from that same scope.
- The composition rejects an ArtifactStore whose fixed scope differs from the Job scope.
- The local SDK accepts injected Run and Definition stores while retaining filesystem defaults for local development.
- Gazette stage handlers are an explicit allowlist. The executor creates the scoped facade and passes it, the authenticated scope, the scoped ArtifactStore and the stage payload to the selected handler. Unknown stages fail closed.

Add a separate worker-to-gateway Gazette driver. It sends stage requests to `/v1/internal/jobs/{job_id}/stages/{stage}` using a worker credential. The gateway revalidates the live Job claim and derives scope again. The existing service-token route API worker remains available for compatibility, but the new gateway-specific worker factory does not use that path.

The worker gateway request envelope contains only `request` and `checkpoint` objects. The executor validates that envelope and passes those objects separately to the selected handler together with the scoped Foundry facade, authenticated scope and ArtifactStore. The handler returns a JSON object with `outcome`, `checkpoint_updates`, optional `artifact_refs`, `run_ids` and `detail`. The worker-side gateway driver validates this shape before the durable Job worker commits the next checkpoint.

## Security and operational boundaries

- The connection factory, worker credential resolver, object store and private runtime-root factory are trusted deployment dependencies.
- Tenant/project scope must originate from the gateway's authenticated Job claim, never request payload, headers or worker environment.
- The gateway checks live Job ownership and stage checkpoint on every request; worker credentials alone do not authorize a Job.
- The stage-effect ledger continues to quarantine ambiguous gateway calls rather than automatically repeating them.
- This decision does not supply production JWT verification, object-store credentials, a DB connection pool, deployment configuration or live migrations.
- The Gazette domain handlers remain deployment-supplied. This composition creates the correct tenant-scoped Foundry facade but does not claim that route acquisition, review, reconstruction and validation have all been ported from the legacy API into those handlers.
- PostgreSQL RLS must be tested using the intended non-superuser, non-`BYPASSRLS` application role before production use.
- No live database migration or service deployment is authorized by this ADR.

## Consequences

The internal gateway can now host stage handlers that execute through one tenant-scoped Foundry facade instead of receiving an unscoped filesystem-backed runtime. The durable worker has a distinct authenticated gateway client path, separating machine-to-machine worker identity from the legacy GIS service token. A subsequent implementation must port and test the concrete Gazette domain stages behind this handler contract before the new path can replace the existing service in production.
