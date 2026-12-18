# Foundry Platform — Implementation Package and Work Breakdown

**Version:** 1.0-draft  
**Status:** Engineering plan; implementation and deployment states must be updated as work is verified.

## Package A — Repository and release hygiene
- Establish one authoritative mainline and close/merge/retire overlapping stacked branches.
- Define branch protection and required CI checks.
- Add architecture decision records for Workspace/Project, Deployment, asynchronous Run lifecycle and provider-neutral worker adapters.
- Generate a machine-readable implementation inventory from tests/manifests where practical.
- Add a reproducible local developer environment and small synthetic fixtures.

**Exit:** clean CI and reproducible install from a clean checkout.

## Package B — Domain and persistence model
- Preserve existing Artifact, Capability, Implementation, Geo-Cell, Recipe, Run and Validation Report contracts.
- Add versioned contracts for Workspace, Project, Environment, Deployment, Endpoint, Usage Record and Event only after reviewing existing schemas and storage patterns.
- Define immutable identifiers, checksum rules and lifecycle/state transitions.
- Design tenant-scoped metadata persistence and RLS tests.
- Keep large bytes in object storage, not relational JSON columns or Git.

**Exit:** migration plan, schema validation, RLS positive/negative tests and backup/restore proof.

## Package C — Control API
- Authentication adapter to Core identity.
- Workspace/Project authorization middleware.
- Artifact upload session and metadata registration.
- Capability/Cell/Recipe discovery and immutable definition APIs.
- Recipe validation and dependency resolution.
- Run create/read/cancel/retry/event APIs.
- OpenAPI source, generated clients and compatibility policy.

**Exit:** API contract tests and a client can complete a full lifecycle without reading private database tables.

## Package D — Execution platform
- Define ComputeAdapter protocol and conformance suite.
- Keep local Docker adapter as baseline.
- Harden existing authenticated remote worker.
- Add bounded async dispatch and durable queue.
- Implement worker lease, heartbeat, cancellation and cleanup.
- Capture resource use, runtime digest and structured events.
- Support Vercel Sandbox adapter for short isolated jobs where plan and workload fit.
- Support container/batch workers for larger and longer jobs without coupling Recipe semantics to the provider.

**Exit:** same Recipe passes conformance and produces equivalent declared outputs on two supported worker adapters.

## Package E — Developer experience
- Console information architecture and project switcher.
- CLI config, authentication and local Run commands.
- Python remote SDK and TypeScript SDK.
- Recipe editor with DAG visualization and validation.
- Preview diffs and per-node execution detail.
- Artifact explorer with spatial metadata and provenance.
- API explorer and copyable endpoint examples.

**Exit:** developer can move from local project to preview and reproduce the same run.

## Package F — Deployments and operations
- Deployment object and immutable revisions.
- Endpoint gateway and request-to-Run correlation.
- Promote, rollback, suspend and retire.
- Endpoint health, service metrics and deployment logs.
- Project quotas, usage reporting, budget ceilings and alerts.
- Operational runbooks and incident response.

**Exit:** an external app can call a deployed Recipe endpoint and operators can inspect, limit, roll back and audit it.

## Package G — Spatial intelligence
- Route Intelligence as first project template.
- Evidence model for source assertions, freshness, conflict and confidence.
- Route/network domain model and topology validation.
- Decision-specific Recipes and method critics.
- Human review and signed acceptance evidence.
- Later domain templates only after repeatable demand.

**Exit:** RouteTool consumes a versioned Foundry deployment and displays returned Run/Artifact/Validation references.

## Package H — Distribution
- Complete deterministic Workflow Distribution Package format.
- Private import/export and dependency verification.
- Compatibility report for target Workspace.
- Foundry Exchange catalogue only after rights and publisher governance.

**Exit:** independent Workspace imports and reproduces a package without hidden dependency substitution.

## Engineering order

1. Release hygiene and CI.
2. Product/architecture contracts and status inventory.
3. Local-first console and CLI.
4. Multi-tenant control API and persistence.
5. Durable execution.
6. Preview and Deployment lifecycle.
7. External app integration.
8. Spatial intelligence and package distribution.
9. Marketplace only when real supply and demand exist.

## Explicit release gates

Do not:
- merge an unverified implementation because the product vision is ambitious;
- mark preview as production;
- provision paid compute or storage without an explicit budget decision;
- use a Hobby plan for commercial production;
- migrate private data or change RLS without tests;
- publish customer data or credentials in fixtures;
- silently switch worker/provider implementations;
- let AI generate executable code that bypasses implementation conformance.
