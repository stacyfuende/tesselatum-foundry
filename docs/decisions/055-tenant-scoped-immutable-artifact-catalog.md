# ADR-055: Tenant-scoped immutable Artifact catalog

- Status: Accepted
- Date: 2026-12-13

## Context

The existing `FileSystemArtifactStore` is a local execution adapter. Its
metadata key is only `artifact_id + version`, and its `file://` object URI
is not portable across hosts. It cannot safely serve multiple tenants or
projects. Job ownership checks do not solve Artifact authorization.

## Decision

Introduce a PostgreSQL Artifact catalog keyed by
`tenant_id + project_id + artifact_id + version`. Every metadata lookup and
byte read must begin with an authoritative tenant/project scope. The catalog
stores immutable metadata, checksum, size, provider, and opaque object key.
Updates, deletes, and truncation are rejected by database triggers.

Object bytes are written to a content-addressed object-store interface before
the metadata transaction. The first adapter is a local filesystem adapter
for development. Production object storage must implement the same interface
using a durable shared provider and must be configured separately.

A failed metadata transaction can leave an unreferenced content-addressed
object. Such objects are harmless but require a delayed garbage-collection
process that checks all catalog references before deletion. The catalog never
claims exactly-once object writes or atomic transactions across PostgreSQL and
an external object store.

## Security and operational constraints

- Tenant and project IDs are mandatory arguments to every catalog operation.
- API callers must obtain those IDs from a verified application principal or
  authenticated worker Job claim, never from request JSON.
- Artifact IDs are not globally addressable through the catalog repository.
- Checksums and byte lengths are verified on reads.
- PostgreSQL row-level security is enabled and forced on foundry_artifacts.
  A policy requires transaction-local foundry.tenant_id and
  foundry.project_id settings for both reads and writes. The catalog sets
  these with set_config(..., true) inside every operation transaction, so
  pooled connections do not retain a prior request's scope.
- The runtime database role must not be a superuser and must not have
  BYPASSRLS; superusers and BYPASSRLS roles bypass row-level security even
  when it is forced. Use a least-privilege application role and keep migration
  credentials separate. The integration assertion checks that RLS and the
  policy are installed; if CI connects as a superuser, that run does not prove
  row filtering under the runtime role.
- The existing local API composition is unchanged and remains single-service,
  filesystem-backed, and not multi-tenant.
- Migration 0004 is committed as source only; no live database was migrated.
  RLS enforcement must be verified using the actual non-superuser runtime role
  before the catalog is exposed to tenant-facing traffic.

## Consequences

This creates a concrete metadata authorization boundary and a replaceable
object-store contract. It does not yet wire the catalog into `LocalFoundry`,
the Gazette endpoints, review Artifact verification, or the worker runtime.
Those integrations must be completed before enabling tenant-scoped API routes.
