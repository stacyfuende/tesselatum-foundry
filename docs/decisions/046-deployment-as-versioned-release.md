# ADR-046: Deployment as a versioned release

**Status:** Proposed  
**Date:** 2026-12-18

## Context

A Recipe describes a computation graph. A Run is one attempt to execute it. Neither object represents a long-lived service that external applications can call repeatedly. A Vercel-like spatial developer lifecycle needs an explicit release object.

## Decision proposed

Introduce a **Deployment** as a platform-level release object. It pins an exact Recipe version, dependency lock, Cell and Capability versions, implementation manifests, runtime image digest, endpoint contract, region, authorization policy, resource limits and validation evidence.

A Deployment revision is immutable after creation. Promotion changes the active revision pointer. Rollback reactivates a previous revision without mutating any Deployment, Recipe, Run or Artifact.

An Endpoint is a stable interface bound to an active Deployment revision. A request to an Endpoint is authorized, metered and correlated to a Run or service execution record.

## Consequences

- Deployment is not embedded in Recipe schema.
- "latest" aliases are not allowed in a release dependency lock.
- Preview and production are separate environments and configuration scopes.
- Endpoint authentication, quotas, observability and rollback are part of the release contract.
- No hosted Deployment feature is implied until API, persistence, worker and acceptance tests exist.

## Alternatives considered

- Treat Recipe as deployment: rejected because a reusable definition is not a running service.
- Treat Run as deployment: rejected because a Run is a single attempt, not a stable endpoint.
- Store a mutable Recipe pointer in an API route: rejected because it is not reproducible and rollback semantics are ambiguous.
