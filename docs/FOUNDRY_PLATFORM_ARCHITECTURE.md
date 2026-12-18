# Foundry Platform — System Architecture

**Version:** 1.0-draft  
**Status:** Target architecture; staged implementation required.

## 1. Architecture at a glance

Foundry is a spatial control plane connected to one or more spatial compute planes.

- **Control plane:** identity context, workspaces, projects, registries, versioned definitions, dependency resolution, deployment configuration, policy, run orchestration and audit.
- **Data plane:** reads permitted Artifacts, executes exact implementations, validates outputs, writes immutable Artifacts and emits events.
- **Developer plane:** console, CLI, SDK, APIs and documentation.
- **Intelligence plane:** evidence retrieval, spatial entity models, intent interpretation, workflow planning and critique. It must use the canonical control/data-plane contracts rather than bypass them.

A project can use multiple compute providers. A provider outage must not corrupt canonical Artifact, Recipe or Run records.

## 2. Logical architecture

```mermaid
flowchart TB
  DEV[Developer / Analyst / Product App] --> UI[Foundry Console / CLI / SDK]
  UI --> API[Foundry Control API]
  API --> IAM[Core Identity / Workspace Policy]
  API --> REG[Artifact, Capability, Cell, Recipe Registries]
  API --> PLAN[Dependency Resolver / Planner]
  PLAN --> ORCH[Run & Deployment Orchestrator]
  ORCH --> QUEUE[Durable Job Queue]
  QUEUE --> ADAPTER[Compute Adapter Interface]
  ADAPTER --> LOCAL[Local Docker Worker]
  ADAPTER --> SB[Vercel Sandbox Adapter]
  ADAPTER --> REMOTE[Remote Worker / Container Service]
  LOCAL --> CRITIC[Independent Validators / Spatial Critic]
  SB --> CRITIC
  REMOTE --> CRITIC
  CRITIC --> STORE[Artifact & Run Stores]
  STORE --> API
  ORCH --> OBS[Events / Logs / Metrics / Traces]
  OBS --> UI
  APP[RouteTool / SiteSelector / Other Apps] --> API
```

## 3. System boundaries

### Tessellatum Core
Core is the shared platform foundation:
- identity and authentication;
- Workspace membership and entitlements;
- authoritative user and organisation identity;
- shared storage and data access policy;
- platform-wide audit and commercial records when required.

Foundry owns the spatial domain contracts and execution semantics. Do not create duplicate identity systems or put spatial algorithm semantics into Core.

### Foundry control plane
Owns:
- Workspace-scoped Projects and environments;
- canonical Artifact, Capability, implementation, Geo-Cell and Recipe references;
- semantic validation and dependency resolution;
- Run creation, state transitions and retry identity;
- Deployment revisions and endpoint configuration;
- policy decisions, audit events and usage records;
- provider-neutral worker dispatch.

### Foundry compute plane
Owns:
- bounded, isolated execution;
- data staging and output return;
- runtime and implementation identity;
- execution events and resource measurements;
- independent output critics where feasible.

Workers are replaceable adapters. Local Docker and current remote HTTP worker are existing foundations. Vercel Sandbox is one adapter, not the platform itself.

### Consuming applications
RouteTool, SiteSelector and other applications own their customer-facing UX, domain-specific business rules and user entitlement checks. They call Foundry through a versioned API and receive Run IDs, Artifact references and Validation Reports. They do not import Foundry's private database or duplicate its schemas.

## 4. Canonical execution lifecycle

1. **Create request:** authenticated actor submits a Project-scoped Recipe version, exact Artifact refs and idempotency key.
2. **Authorize:** verify Workspace membership, Project access, Artifact rights declaration and execution policy.
3. **Resolve:** fetch exact Cell/Capability versions, implementation manifest, runtime image digest and dependencies.
4. **Validate:** schema, references, DAG, ports, CRS, units, data limits, resource policy and applicable rights/security checks.
5. **Plan:** construct an immutable execution plan with topological order, dependency graph and selected worker classes.
6. **Queue:** persist the Run before dispatch; return a Run ID and accepted status.
7. **Execute:** stage inputs, execute isolated nodes, capture logs and intermediate Artifacts according to retention policy.
8. **Critique:** independently validate output contracts, geometry/raster integrity, operation-specific methodology and declared acceptance criteria.
9. **Commit:** persist immutable outputs, Run terminal state and Validation Reports.
10. **Expose:** allow authorized users/apps to retrieve results and provenance.
11. **Retry:** create a new Run attempt linked to the prior attempt; never overwrite a terminal Run.

A request accepted by the API is not a successful Run. A successful process exit is not a passed validation report.

## 5. Deployment lifecycle

A Deployment is a new platform-level object and is distinct from a Recipe and Run.

A Deployment revision MUST pin:
- Workspace and Project;
- exact Recipe ID/version/checksum;
- exact Geo-Cell and Capability versions;
- selected implementation IDs, versions and manifest checksums;
- runtime image digest and environment profile;
- endpoint input/output contract;
- authentication mode and authorization policy;
- region and resource limits;
- validation policy and acceptance evidence;
- creation actor, timestamp and source revision.

State model:
- draft;
- validating;
- ready;
- active;
- degraded;
- suspended;
- retired;
- failed.

Promotion creates a new immutable revision. Rollback changes the active revision pointer to a previous known-good revision; it does not mutate either revision or any Run.

## 6. Compute adapter contract

The orchestrator dispatches through a provider-neutral interface. A worker adapter must expose equivalent lifecycle semantics:

- create execution environment;
- attest worker/runtime identity to the control plane;
- stage exact input Artifact versions;
- execute a declared implementation;
- emit structured progress and logs;
- return output bytes and metadata;
- terminate or clean up;
- report resource usage and failure reason.

Adapter capabilities include:
- supported runtimes and architectures;
- supported Capability/implementation versions;
- maximum input/output size;
- CPU, memory, scratch and wall-time ceilings;
- network policy support;
- region and data residency;
- persistent or ephemeral execution;
- concurrency and queue semantics;
- cost model.

No adapter may silently run a different implementation because the requested one is unavailable.

## 7. Workload classes

| Class | Example | Execution pattern | Target |
|---|---|---|---|
| Interactive | metadata inspection, small vector operation | synchronous, bounded | API/function or warm worker |
| Standard | project Recipe with several nodes | asynchronous Run | queue + isolated worker |
| Heavy | large raster, imagery, graph or model processing | long-running, chunked | container worker / batch service |
| Scheduled | periodic data refresh or monitoring | durable schedule + Run | scheduler + queue |
| External service | RouteTool asks for a route analysis | authenticated service request | deployed endpoint + worker |

The API must not hold open a serverless HTTP request for a long-running geospatial computation. It should create the Run, dispatch it, and return a Run ID; clients poll or subscribe to status.

## 8. Data architecture

- Metadata and versioned definitions live in a transactional store with explicit tenant/workspace scoping.
- Large data bytes live in object storage; metadata contains stable object references, checksums, media type, size, spatial metadata and rights/provenance.
- PostGIS is used for queryable spatial metadata and domain indexes when a demonstrated workload needs it, not as a requirement for every execution.
- Workers stage only the exact objects they are authorized to read.
- Outputs are immutable and content-checksummed.
- Intermediate files are subject to explicit retention and cleanup.
- Git stores code, contracts, schemas, fixtures and documentation—not production datasets or customer Artifacts.

Core's existing Supabase project and private bucket are the initial identity/storage integration. Any Foundry-specific schema or migration requires a separate reviewed design and RLS tests; the current app's Storage-only path is not a complete multi-tenant metadata store.

## 9. Reliability and idempotency

- Run creation uses client-provided idempotency keys scoped to actor and Project.
- Queue delivery is treated as at-least-once; workers must be idempotent against a Run/node attempt identity.
- A Run is persisted before dispatch.
- A lease/heartbeat prevents duplicate active ownership where a queue supports it.
- Timeouts and cancellation become explicit terminal states.
- Retry creates a new attempt with a link to the previous Run.
- Output commit uses unique immutable paths and checksums.
- Orphaned staged files and abandoned leases are cleaned by a reconciler.
- Run and Deployment state changes emit append-only events.

## 10. Regional and data locality model

Projects declare data residency constraints and preferred regions. Artifact locations, worker region and service endpoint region are explicit. Cross-region transfers are visible and policy-controlled. The platform must not imply that selecting a worker region guarantees all storage, logs, backups or provider metadata remain in that region.

## 11. Current implementation versus target

**Implemented foundations:** contracts, registries, local Docker execution, sequential Recipe runner, immutable definitions, local SDK, initial remote worker HTTP transport, validation evidence, and current Route Intelligence vertical slice.

**Partially implemented:** remote worker hardening, raster capability, API authentication and service lifecycle, deployment/preview concepts, parallel scheduling and complete run orchestration.

**Not implemented as a hosted platform:** Workspace/Project control plane, multi-tenant network API, durable queue orchestration, deployment object and endpoint management, generated SDKs, complete observability, billing/quotas and Exchange.

Do not describe a proposed layer as live until its acceptance tests and deployment evidence exist.
