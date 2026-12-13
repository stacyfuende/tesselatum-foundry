# ADR-056: Tenant-scoped Gazette review Artifact verification

- Status: Accepted
- Date: 2026-12-13

## Context

The trusted review-resume service previously depended on a generic Artifact
verifier contract, with a filesystem adapter that can look up records by
Artifact ID/version alone. That is suitable only for local single-tenant
execution. It cannot enforce project ownership when the same logical
Artifact ID exists in multiple projects.

## Decision

The review verifier contract now requires tenant and project scope for every
verification. `PostgresGazetteReviewArtifactVerifier` resolves each reference
through the immutable PostgreSQL Artifact catalog, checks the returned scope,
role, JSON media type, SHA-256 reference, direct parent queue lineage, and
stored bytes. The review-resume service derives scope exclusively from the
verified application principal and supplies it to the verifier.

The filesystem verifier remains available only as a development adapter. It
explicitly does not provide tenant isolation and must not be used by a
multi-tenant API composition.

## Consequences and limits

- Cross-project Artifact ID guessing fails at the catalog lookup boundary.
- Review decisions remain bound to the exact paused queue snapshot.
- The adapter does not yet make the existing Gazette route API tenant-aware;
  the API and worker stage endpoints still need authenticated Job context and
  catalog-backed Artifact reads/writes.
- The object-store provider and catalog must be composed with a trusted
  database connection and least-privilege deployment credentials.
- No live database migration or deployment is implied by this decision.
