# ADR-060: Tenant-scoped immutable Geo-Cell and Recipe definitions

- Status: Proposed
- Date: 2026-12-13
- Decision owners: Tessellatum Foundry

## Context

The local Foundry SDK stores versioned Geo-Cell and Recipe definitions in a filesystem registry. A tenant-bound Run repository does not isolate execution if Recipe and Cell lookup can still read a shared filesystem registry. Definition identity and version are part of execution provenance and must be resolved within the same tenant/project boundary as Runs and Artifacts.

## Decision

Add a PostgreSQL-backed immutable definition catalog, bound to one trusted tenant/project by the server composition root.

- Definition key: tenant, project, kind (`cell` or `recipe`), definition ID and exact version.
- Persist the full schema-validated definition record, including creator, creation timestamp and SHA-256 checksum.
- Repeated insertion of the same definition content by the same creator is idempotent and returns the original immutable record.
- Reuse of an exact scoped key with different content or creator is rejected.
- Database triggers reject UPDATE, DELETE and TRUNCATE; definitions are append-only.
- Forced RLS and explicit tenant/project predicates protect reads and writes.
- The repository preserves the `VersionedDefinitionStore` method surface (`put_cell`, `put_recipe`, `get_cell`, `get_recipe`, `get`, `list_records`).

The adapter receives scope only at trusted construction time. It does not accept tenant/project values on individual operations and must not be constructed from browser or API request fields.

## Boundaries

- This does not make the entire Foundry runtime multi-tenant: Artifact and Run repositories must also be injected from trusted composition, and API/worker identity enforcement remains a separate boundary.
- The current CI database role is privileged; CI verifies policy definitions and immutability triggers but does not prove production RLS filtering. A non-superuser, non-`BYPASSRLS` role test is required before production use.
- The migration is not applied to any live database.
- Existing local filesystem storage remains the default for local SDK use.

## Consequences

The local SDK can accept a tenant-bound definition store without changing Recipe execution semantics. A trusted composition root can now provide a tenant/project-specific catalog for definition reads and writes. Migration ordering and database role grants remain deployment responsibilities.
