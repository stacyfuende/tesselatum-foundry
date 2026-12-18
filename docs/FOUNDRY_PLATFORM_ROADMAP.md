# Foundry Platform — Roadmap and Acceptance Gates

**Version:** 1.0-draft  
**Planning rule:** Sequence by validated platform dependency and customer value, not by feature count.

## North star

A developer can build, preview, validate, deploy and operate a spatial workflow through Foundry, then consume it from an independent application through a stable API.

## Stage 0 — Stabilise the foundation

**Purpose:** Make the existing contracts and execution base trustworthy.

Deliver:
- reconcile active branches and PRs; no duplicate competing implementations;
- CI passes for schema, lint, unit, Docker and PostGIS conformance where required;
- package installation and SDK tests pass from a clean environment;
- remote worker timeout, concurrency, authentication and failure semantics reviewed;
- route-intelligence proof documented as a domain workflow, separate from canonical capability/Recipe primitives;
- deployment 500 root cause fixed and authenticated owner acceptance completed;
- runtime snapshot/image build documented and reproducible.

Acceptance:
- clean CI on the release commit;
- no unresolved critical security or data-integrity defect;
- exact reproducible environment and dependency manifest;
- one complete Route Intelligence Run with stored source, output, lineage and validation evidence.

## Stage 1 — Foundry Developer Console

**Purpose:** Turn the existing viewer into the first coherent platform control surface.

Deliver:
- Home with truthful platform status and recent activity;
- Projects and environments with explicit lifecycle;
- Data/Artifacts with metadata and provenance;
- Build area for Capabilities, implementations, Geo-Cells and Recipes;
- Run detail with events, node outputs and validation;
- clear implemented / partial / planned status;
- mobile-responsive console and accessible keyboard navigation.

Acceptance:
- no decorative metrics or fake operational states;
- every live action is connected to a real API;
- planned modules are visibly marked and cannot be mistaken for live functionality;
- owner-only access remains intact until Workspace authorization is implemented.

## Stage 2 — Local-first Developer Workflow

**Purpose:** Make Foundry useful without a paid hosted runtime.

Deliver:
- stable Python SDK local mode;
- CLI for login, project config, Artifact validation, Recipe validation, local Run and package export;
- deterministic local execution with Docker worker adapters;
- lockfile for exact dependencies and runtime identity;
- local preview report equivalent to the hosted Run record;
- starter project for Route Intelligence.

Acceptance:
- a developer clones a project and reproduces a documented Run using a bounded fixture;
- no hosted paid compute is required;
- local and remote outputs pass the same capability conformance tests.

## Stage 3 — Hosted Control API and Durable Runs

**Purpose:** Expose the canonical engine as an authenticated service.

Deliver:
- Workspace/Project authorization model;
- Artifact upload sessions and metadata registry;
- hosted Capability/Cell/Recipe registry;
- asynchronous Run API with idempotency;
- durable queue, worker leases, retries and cancellation;
- remote worker adapter interface and signed callback/event transport;
- generated OpenAPI spec and Python/TypeScript clients.

Acceptance:
- accepted Runs survive API restarts and deployment rollouts;
- duplicate messages do not create duplicate committed outputs;
- retries create new attempts;
- tenant-isolation tests pass;
- large/long workloads do not depend on open HTTP requests.

## Stage 4 — Preview, Deploy and Operate

**Purpose:** Deliver the Vercel-like release lifecycle.

Deliver:
- Preview Environment for exact Recipe + dependency + Artifact versions;
- Deployment object and immutable revisions;
- stable authenticated endpoint per Deployment;
- promote/rollback workflow;
- service health and endpoint metrics;
- logs, traces, run events and resource usage;
- rate limits, quotas, budget alerts and audit history.

Acceptance:
- the exact tested preview revision can be promoted without rebuilding different dependencies;
- endpoint contract tests pass;
- rollback reactivates a previous revision;
- all requests resolve to a recorded Deployment revision and create traceable Runs.

## Stage 5 — Spatial Intelligence Layer

**Purpose:** Make the platform understand domain context without hiding computation.

Deliver only when a defined use case requires it:
- spatial entity and relationship graph;
- temporal evidence and change tracking;
- source freshness and conflict resolution;
- intent-to-Recipe planning with inspectable plan;
- Spatial Critic evidence and human review;
- domain-specific knowledge models, beginning with Route Intelligence.

Acceptance:
- an operational question can be answered with a traceable evidence chain;
- inferred facts are labelled separately from observed facts;
- uncertainty and unassessed dimensions are visible;
- user approval gates consequential actions.

## Stage 6 — Foundry Exchange

**Purpose:** Distribute and commercialise reusable work after technical and governance maturity.

Deliver:
- deterministic Workflow Distribution Package;
- private package sharing and import;
- publisher identity, rights and dependency verification;
- public listings only after quality, security and moderation policy;
- commercial pricing/entitlements outside canonical Recipe contracts.

Acceptance:
- imported package validates all dependencies and checksums;
- no executable code is silently installed;
- data redistribution rights are explicit;
- catalogue claims reflect actual conformance and validation evidence.

## What is not on the immediate roadmap

- broad autonomous agents;
- multi-cloud federation before a second compute adapter is needed;
- marketplace payments;
- broad raster, point-cloud, 3D and AI model expansion without a customer-backed workflow;
- a complete new database schema before existing Core and local stores are evaluated;
- a rewrite of accepted capability contracts or execution tests.

## First vertical proof

Route Intelligence remains the first applied proof because it can exercise:
- Artifact ingestion and provenance;
- network data understanding;
- vector and graph computations;
- multi-step Recipe execution;
- independent validation;
- Run history and reusable API consumption by RouteTool.

It is a proving ground, not the product boundary.
