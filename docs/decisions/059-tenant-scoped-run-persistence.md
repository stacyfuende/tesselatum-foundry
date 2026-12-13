# ADR-059: Tenant-scoped durable Run and validation evidence

- Status: Proposed
- Date: 2026-12-13
- Decision owners: Tessellatum Foundry

## Context

Foundry now has a tenant/project-scoped immutable Artifact catalog and a tenant-bound ArtifactStore adapter. The local execution facade can accept that adapter, but it still constructs a filesystem-backed RunRepository and VersionedDefinitionStore. Run records and Validation Reports therefore do not inherit the Artifact catalog's authorization boundary. A tenant-scoped ArtifactStore alone does not make a Foundry execution tenant-safe.

The durable Job repository is separately scoped by tenant and project. Jobs correlate to Runs and Artifacts, so execution evidence must have the same ownership boundary before a trusted worker can safely execute a Gazette stage against tenant-owned data.

## Decision

Introduce a PostgreSQL execution-evidence repository with mandatory `tenant_id` and `project_id` on every read and write.

The first increment covers:
- Run lifecycle records, keyed by tenant, project and Run ID.
- Append-only Run event history, with a per-Run sequence.
- Immutable Validation Reports, keyed by tenant, project and report ID.
- Transaction-local PostgreSQL RLS context, using the same `foundry.tenant_id` and `foundry.project_id` settings as the Artifact catalog.
- Database-enforced rejection of Run event UPDATE, DELETE and TRUNCATE.
- Conditional Run transitions performed under a row lock; terminal Runs cannot be changed.
- Immutable Run provenance fields and allowed transition fields remain enforced by the repository contract, with database state checks as a second line of defence.

The repository API must require tenant/project scope explicitly. It must not infer scope from Run IDs, request bodies, headers, worker environment variables, or globally unique identifiers. The trusted worker composition root supplies the scope from the claimed Job and constructs a scope-bound repository adapter.

Run records may retain a JSONB contract payload for compatibility with the existing Run schema. Indexed columns (status, timestamps, creation sequence) are projections used for concurrency and query efficiency; they must be checked against the payload on read. Event rows are canonical append-only history; returned Run documents may expose the legacy `events` projection assembled from those rows.

Validation Reports are immutable records with a canonical checksum. A repeated identical insert is idempotent; a different payload under the same scoped ID is a conflict.

## Boundaries

- This ADR does not authorize applying a migration to any live database.
- It does not make the existing local filesystem RunRepository multi-tenant.
- It does not yet tenant-scope Geo-Cell or Recipe definitions; those require a separate immutable definition catalog and migration.
- It does not wire the repository into the public GIS API or the worker gateway.
- PostgreSQL RLS is defence in depth, not a substitute for explicit SQL scope predicates. The production application role must be non-superuser and must not have `BYPASSRLS`.
- Object storage remains a separate concern; Run and Validation Report records store Artifact references, not Artifact bytes.

## Consequences

The existing `RunRepository` contract must be preserved where practical so Run services and Recipe execution can use an injected repository. `LocalFoundry` must accept a RunRepository-compatible adapter rather than silently creating local filesystem state in a tenant-scoped runtime.

Before a Gazette stage executor can be considered tenant-isolated, the trusted composition root must inject both a tenant-bound ArtifactStore and a tenant-bound Run/Validation repository. Definition reads must also be tenant-scoped before recipe or cell execution is exposed to multiple tenants.
