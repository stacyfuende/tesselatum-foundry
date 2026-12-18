# Foundry Platform — Specification Package

**Package version:** 1.0-draft  
**Date:** 18 December 2026  
**Purpose:** A complete product and engineering baseline for evolving Foundry into the developer platform for spatial systems.

## Read in this order

1. [Product specification](FOUNDRY_PLATFORM_SPEC.md) — product promise, users, Vercel-to-spatial mapping, user journeys, navigation and acceptance criteria.
2. [System architecture](FOUNDRY_PLATFORM_ARCHITECTURE.md) — control/data/developer/intelligence planes, lifecycle, compute adapters, data and reliability.
3. [API and SDK specification](FOUNDRY_PLATFORM_API.md) — proposed resource endpoints, asynchronous Run contract, Deployment API, events, CLI and SDK.
4. [Security, governance and operations](FOUNDRY_PLATFORM_SECURITY.md) — tenancy, Artifact governance, sandboxing, network policy, validation, secrets, observability, retention and cost.
5. [Roadmap and acceptance gates](FOUNDRY_PLATFORM_ROADMAP.md) — staged product maturity and the first Route Intelligence proof.
6. [Implementation work breakdown](FOUNDRY_PLATFORM_IMPLEMENTATION_PLAN.md) — engineering packages, order and exit criteria.

## Existing canonical foundations (preserve)

- [Project vision](PROJECT_VISION.md)
- [Architecture](../ARCHITECTURE.md)
- [Project status](PROJECT_STATUS.md)
- [Decision register](decisions/README.md)
- [Workflow Distribution Package proposal](WORKFLOW-DISTRIBUTION-PACKAGE-PROPOSAL.md)
- [v0.1 acceptance criteria](../tests/acceptance/README.md)

## Proposed platform architecture decisions

- [ADR-045 — Workspace and Project boundaries](decisions/045-workspace-and-project-boundaries.md)
- [ADR-046 — Deployment as a versioned release](decisions/046-deployment-as-versioned-release.md)
- [ADR-047 — Durable Run orchestration and compute adapters](decisions/047-durable-run-orchestration-and-compute-adapters.md)

These ADRs are proposed, not accepted; implementation requires review and migration/security tests.

## Platform contract boundaries

The platform package adds Workspace, Project, Environment, Deployment, Endpoint, Usage Record and Event concepts around the canonical execution model. It does not replace Artifact, Capability, Implementation, Geo-Cell, Recipe, Run or Validation Report, and it does not alter accepted schema contracts by implication.

## Status vocabulary

- **Implemented:** code and corresponding tests exist.
- **Verified:** the exact commit passed the required CI/runtime tests.
- **Partial:** code exists but a documented part of its lifecycle or verification is incomplete.
- **Proposed:** specified but not implemented.
- **Deferred:** intentionally excluded until a demonstrated need.

Never use “available”, “live” or “production-ready” for a proposed feature.
