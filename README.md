# Tessellatum Foundry

Tessellatum Foundry is the developer platform for spatial systems: the Vercel-like build, preview, deploy and operate experience for spatial data, workflows and services. Its contracts-first computation substrate describes, composes, executes, validates and reproduces spatial computations across compatible engines and execution environments.

The repository follows a contracts-first implementation sequence. The first milestone is a dependable, auditable spatial computation system—not a general-purpose GIS application and not an AI demo.

## Current status

- [x] Repository and architectural decision register established.
- [x] Core domain contracts drafted as JSON Schema.
- [x] JSON Schema validator and Recipe graph semantic validator implemented with CI tests.
- [x] Spatial metadata, CRS and measurement-unit validation implemented.
- [x] Engine-independent vector.buffer contract and shared request validator implemented.
- [x] Independent Shapely and PostGIS vector.buffer implementations pass shared geometry conformance.
- [x] Canonical Capability registry and conformance-gated implementation registry implemented.
- [x] Immutable versioned Cell and Recipe definition storage implemented.
- [x] Local Docker execution path for one vector.buffer Geo-Cell implemented and integration-tested.
- [x] Sequential Recipe runner resolves upstream Runs to immutable Artifacts and preserves node lineage.
- [x] Installed distribution packages schemas, Capability contracts, and implementation manifests.
- [x] Minimal local Python SDK composes canonical registries, immutable stores, and sequential Recipe execution.
- [~] Execution/output validation and operation-specific methodological evidence are implemented for vector.buffer and vector.reproject. Rights provenance evidence records declarations and lineage without inferring permission. Analytical suitability, area-of-use/accuracy review, and authoritative rights/security policy evaluation remain outstanding.
- [~] Recipe orchestration dispatches through exact capability-version runner registrations. vector.buffer@1.0.0 and vector.reproject@1.0.0 now have separate Run services and isolated local Docker workers; a mixed-capability sequential Recipe is integration-tested. Parallel scheduling remains outstanding.
- [~] Authenticated HTTPS remote worker adapter and HTTP execution service implemented; deployment hardening and end-to-end remote Run conformance remain outstanding.
- [~] Initial raster capability (band statistics) is under review; kernel/critic and packaging exist on a feature branch, but CI verification and Run/Artifact/Recipe integration remain outstanding.
- [x] Dependency-free read-only Recipe DAG viewer implemented.
- [x] Deterministic execution cache with immutable output reuse and parameter-based invalidation implemented; cache reuse requires current complete output-validation evidence.
- [~] Local Python SDK is available; authenticated network API and generated client SDK remain outstanding.

Items are marked complete when implementation and corresponding tests are present. Runtime and CI verification are reported separately.

## Foundry's role — the Tessellatum brain

Foundry is the intelligence and computation substrate of Tessellatum. It is not merely a GIS engine, a route-reconstruction service, or a collection of spatial algorithms. Its purpose is to give Tessellatum a coherent way to **observe, understand, reason about, plan, execute, validate, and learn from spatial systems**.

The brain is built from explicit, inspectable components rather than one opaque model:

1. **Observe:** connect to permitted data, documents, services, sensors and external evidence; retain source, time, licence and provenance.
2. **Understand:** resolve spatial entities and their relationships across geometry, networks, time, operations and context.
3. **Reason:** combine domain rules, statistical and computational methods, models and evidence while exposing assumptions and uncertainty.
4. **Plan:** translate an objective into a reviewable, versioned Recipe with declared inputs, dependencies, methods and outputs.
5. **Execute:** dispatch work to the most suitable conformance-tested capability and engine.
6. **Critique:** independently test outputs, methodological suitability, provenance, rights and declared quality requirements.
7. **Learn:** preserve results, decisions, feedback and reusable knowledge so later work starts from accumulated evidence rather than from zero.

Language models may help interpret intent, retrieve context and propose plans. They do not replace explicit contracts, deterministic execution, independent validation or human approval where decisions carry material consequences.

## Near-term product focus — Route Intelligence

**The first applied intelligence domain is route intelligence.** Foundry should build a coherent understanding of route networks as living spatial systems—not simply produce lines on a map.

The near-term route-intelligence layer is concerned with:

- **Network understanding:** routes, stops, segments, junctions, connectivity, directionality, transfer relationships and network structure.
- **Service understanding:** route variants, service patterns, operating context, coverage, service gaps and change over time where evidence is available.
- **Spatial analysis:** network measures, accessibility, catchments, connectivity, proximity, constraints and scenario comparisons.
- **Evidence and change:** source provenance, freshness, conflicting assertions, observed changes and confidence/verification state.
- **Decision support:** explainable answers to operational and planning questions, with the underlying evidence, assumptions, methods and limitations visible.
- **Reusable computation:** versioned capabilities and Recipes that can be composed by RouteTool and other Tessellatum applications.

Route reconstruction from gazetted descriptions is one ingestion capability in this system. **The gazette reconstruction build phase is closed; it is not the near-term roadmap.** Maintain the existing capability and address it only when a specific defect blocks route intelligence. Do not spend further cycles polishing its endpoints or building another reconstruction demo.

### First route-intelligence proof

Build one evidence-backed route intelligence workflow that can ingest an existing route/network dataset, represent its entities and relationships, calculate useful network measures, expose data-quality and evidence limitations, and answer a defined operational question with a reproducible result. Start with data already available or a bounded, rights-cleared fixture. Do not trigger large-area downloads or paid API use without a concrete need.

The first proof should demonstrate:
1. a route/network knowledge model with explicit identifiers and provenance;
2. a reproducible network-analysis Recipe using existing Foundry contracts and capabilities where they fit;
3. independent validation of the analytical outputs and declared limitations;
4. a decision-ready result that a human can inspect and use;
5. a documented interface through which RouteTool or another application can consume the result.

The immediate objective is a useful intelligence capability, not a broad agent platform, an unrelated new product, or a rewrite of the existing contracts-first foundation.

### Explicitly deferred

- General-purpose autonomous agents and opaque model-led execution.
- Broad raster, 3D, temporal and point-cloud expansion without a route-intelligence requirement.
- Parallel scheduling, large SDK expansion and multi-tenant federation without a demonstrated consumer.
- New route-reconstruction features beyond maintenance.
- Large-area Overpass downloads and uncontrolled external API consumption.
- Rewriting working contracts, registries, execution services or conformance tests.

Preserve existing contracts, implementations, decision records and tests. Grow the brain by connecting reusable capabilities to evidence and useful intelligence—not by accumulating disconnected features.

## Python SDK

The local SDK is the first convenience interface over the canonical contracts. It registers exact runners for both vector.buffer and vector.reproject; install the Shapely extra for host-side output validation, then use an explicit persistent directory. Each capability executes through its isolated Docker worker by default:

```bash
pip install 'tessellatum-foundry[shapely]'
```

```python
from pathlib import Path
from tessellatum_foundry import LocalFoundry

foundry = LocalFoundry(Path("./foundry-data"))
foundry.register_cell(cell_definition, created_by="local-operator")
foundry.register_recipe(recipe_definition, created_by="local-operator")

result = foundry.execute_recipe(
    recipe_id="site-selection",
    version="1.0.0",
    actor_id="local-operator",
)
print(result.status, result.execution_id)
```

Pass `reproject_worker` to `LocalFoundry` to override the default reprojection worker; the original `worker` argument remains the vector.buffer worker for compatibility. The facade also exposes `store_artifact`, `get_run`, `list_recipe_runs`, `get_artifact`, `get_validation_report`, and `read_artifact`. The latter verifies the Artifact checksum. This is a local SDK, not an authenticated network API or multi-tenant service. See [ADR-025](docs/decisions/025-local-python-sdk.md).

## Read-only Recipe viewer

Open [viewer/index.html](viewer/index.html) in a browser, then paste a canonical Recipe JSON document or select it from disk. The viewer renders exact Geo-Cell references, directed port dependencies, topological depth, and declared outputs. It is a read-only projection: it does not edit or execute a Recipe and does not replace Foundry's validators. See [viewer documentation](viewer/README.md) and [ADR-028](docs/decisions/028-read-only-recipe-viewer.md).

## Platform specification package

The developer-platform direction is now defined in a dedicated specification package. Start with [Foundry Platform Package](docs/FOUNDRY_PLATFORM_PACKAGE.md), then read the [Product Specification](docs/FOUNDRY_PLATFORM_SPEC.md), [System Architecture](docs/FOUNDRY_PLATFORM_ARCHITECTURE.md), [API and SDK](docs/FOUNDRY_PLATFORM_API.md), [Security and Operations](docs/FOUNDRY_PLATFORM_SECURITY.md), [Roadmap](docs/FOUNDRY_PLATFORM_ROADMAP.md), and [Implementation Plan](docs/FOUNDRY_PLATFORM_IMPLEMENTATION_PLAN.md). These documents describe the target platform; PROJECT_STATUS.md remains the implementation source of truth.

## Start here

1. [Foundry Platform Package](docs/FOUNDRY_PLATFORM_PACKAGE.md) — complete product and engineering baseline.
2. [Project vision](docs/PROJECT_VISION.md) — the long-term Tessellatum ambition and how Foundry contributes to it.
2. [Product estate architecture](docs/PRODUCT_ESTATE_ARCHITECTURE.md) — boundaries between Microproducts, SiteSelector, Foundry and the proposed Foundry Exchange.
3. [Living project status and collaboration guide](docs/PROJECT_STATUS.md) — current implementation, open work, verification gates, and hand-off notes.
4. [Workflow Distribution Package proposal](docs/WORKFLOW-DISTRIBUTION-PACKAGE-PROPOSAL.md) — proposed portable, versioned bundle for distributing and licensing validated Recipes.
5. [Architecture](ARCHITECTURE.md)
6. [Decision register](docs/decisions/README.md)
7. [Schemas](schema/)
8. [v0.1 acceptance criteria](tests/acceptance/README.md)

## Foundational model

1. **Artifact** — a versioned data object.
2. **Capability** — a versioned contract describing an operation.
3. **Geo-Cell** — a declarative, versioned instance of a computation.
4. **Run** — one attempt to execute a Geo-Cell.
5. **Recipe** — a versioned graph composing Geo-Cells.

The Validation Report is a separate evidence object. Implementations are registered separately from Capability contracts. Rights declarations are preserved through vector transformations and linked to their source Artifact; a recorded licence is not treated as proof of permission. See [ADR-038](docs/decisions/038-rights-provenance-evidence.md). Methodological reports distinguish enforceable operation semantics from suitability questions that require analytical purpose, area of interest, and accuracy tolerance. Buffer reports also quantify the radial approximation error implied by `quad_segs`, record cap/join semantics, and compare that error with an optional Cell-declared `buffer_arc_tolerance`. Reprojection reports capture the worker-reported PROJ operation, pipeline definition, accuracy, and area of use from the pinned runtime that performed the transformation; geographic input bboxes are checked against the selected operation's area of use when both are available. These are execution records, not independent cryptographic attestations. See [ADR-043](docs/decisions/043-reprojection-area-of-use-coverage.md). See [ADR-039](docs/decisions/039-methodological-evidence.md), [ADR-040](docs/decisions/040-buffer-arc-approximation.md), [ADR-041](docs/decisions/041-buffer-arc-tolerance.md), and [ADR-042](docs/decisions/042-reprojection-operation-evidence.md). Methodological reports distinguish enforceable operation semantics from suitability questions that require analytical purpose, area of interest, and accuracy tolerance. See [ADR-039](docs/decisions/039-methodological-evidence.md).

## Development principles

- Contracts precede implementations.
- A schema-valid object is not necessarily semantically valid.
- Execution is deterministic where the Capability permits it and always auditable.
- Every Run records the exact versions and inputs it used, and its provenance cannot be rewritten during lifecycle transitions.
- Workers are replaceable, but must conform to a shared execution contract.
- Capability implementations must pass conformance tests before being treated as interchangeable.
- The planner is optional and never required by the execution core.
- Security, provenance, licensing, and cost visibility are architectural concerns.

## Vector capabilities

`vector.reproject@1.0.0` is the second registered vector operation. Its Shapely/pyproj kernel accepts an explicit source CRS from Artifact metadata and an explicit target CRS parameter, uses x/y axis order, rejects ballpark coordinate operations, preserves feature IDs/properties and geometry types, and fails closed on invalid or non-finite geometries. It deliberately does not repair geometry, densify edges, clip, or split antimeridian crossings. Its contract and kernel pass the registered conformance suite in [CI run 502](https://github.com/stacyfuende/tesselatum-foundry/actions/runs/42509028218). It now has a dedicated Run service, local Docker worker, and independent output critic; mixed-capability sequential Recipe execution is tested. It uses the shared spatial output critic 0.2.0 and can reuse deterministic outputs only when the source Run's complete validation evidence, target-CRS invariant, Artifact metadata, rights, and checksum all pass cache checks. See [ADR-033](docs/decisions/033-vector-reproject-crs-semantics.md), [ADR-035](docs/decisions/035-vector-reproject-run-integration.md), and [ADR-037](docs/decisions/037-reprojection-cache-evidence.md).

## First capability: vector.buffer

`vector.buffer@1.0.0` supports Point, MultiPoint, LineString, MultiLineString, Polygon and MultiPolygon inputs. It requires an explicit projected measurement CRS equal to the input CRS, rejects invalid input geometries rather than repairing them, and returns valid Polygon/MultiPolygon outputs while preserving feature IDs and properties. Its first two independent realizations are Shapely and PostGIS; both use the same semantic request validator. The PostGIS adapter requires an unambiguous EPSG CRS and checks the output SRID. Both implementations passed the shared geometry conformance suite in [CI run 173](https://github.com/stacyfuende/tesselatum-foundry/actions/runs/42486888151). That conformance claim is limited to the declared contract and tested cases/tolerances; it does not imply byte-identical geometry encodings.

Install the Shapely backend with the `shapely` extra or the PostGIS backend with the `postgis` extra. The PostGIS adapter does not import or require Shapely. Development installs both extras through `requirements-dev.txt`.

## Canonical runtime data

Canonical JSON Schemas, Capability contracts, and implementation manifests are packaged under `share/tessellatum-foundry/`. The runtime resolves them from the source checkout during development or from the Python installation data prefix when installed as a distribution. CI verifies this through an isolated non-editable install.

## Versioned definitions

Geo-Cells and Recipes are stored separately from Artifacts in an immutable, schema-validated definition store. A definition ID/version cannot be overwritten with different content or creator provenance. Each record carries a SHA-256 integrity checksum. The Recipe runner can resolve a registered Recipe and its exact Cell and Capability versions without accepting caller-modified contract semantics.

## Local execution

The single-cell execution services accept exact vector.buffer and vector.reproject Geo-Cell versions with immutable vector Artifact inputs. Each Run snapshots the exact Capability and Cell versions, Artifact checksum, normalized parameters, implementation manifest checksum, worker identity, and runtime image ID. Both operations execute in a network-disabled, read-only-root, non-root Docker container with resource and file-size limits. The control plane resolves the exact canonical Capability contract and worker implementation manifest, requiring passed conformance for that Capability version. Each Run snapshots the canonical manifest checksum separately from the immutable runtime image ID. It validates the input Artifact and capability-specific spatial preconditions before dispatch; the worker repeats request validation, and the host independently validates the result before registering an immutable output Artifact. Reprojection requires the Cell's declared target CRS to match its output contract. Its deterministic cache key includes the target CRS, exact implementation manifest checksum, runtime image digest, and shared output-critic version; cache reuse requires the target-CRS finding and complete source validation evidence.

The sequential Recipe runner composes vector.buffer and vector.reproject cells in deterministic topological order. A mixed Recipe that reprojects WGS84 point data to UTM 37S and then buffers it is covered by Docker/PostGIS CI. It resolves each downstream cell-output binding to the actual Artifact produced by the upstream Run, records the source Run and output port in the downstream input snapshot, and pins the exact runtime image digest independently for each capability runner used by the Recipe. Failed nodes stop downstream scheduling without rewriting successful upstream Runs. General parallel scheduling and additional capability families remain future work. Authenticated HTTP adapters and a matching remote spatial worker service support vector.buffer and vector.reproject behind a trusted TLS ingress. Build the service image with `docker build -f workers/vector_buffer/Dockerfile.remote -t foundry-spatial-worker-remote .`; the original local Dockerfile and CLI entrypoint remain unchanged. By default the service advertises vector.buffer@1.0.0. To deploy reprojection instead, configure `FOUNDRY_WORKER_CAPABILITY_ID=vector.reproject`, `FOUNDRY_WORKER_CAPABILITY_VERSION=1.0.0`, and `FOUNDRY_IMPLEMENTATION_ID=vector-reproject-pyproj-shapely`. Each process advertises and executes exactly one capability version. The service requires a bearer token and an explicitly configured immutable runtime image digest; it rejects unauthenticated requests, unsupported capability versions, oversized bodies, and redirects. Keep it on a private network, terminate TLS at a trusted ingress, and apply container CPU, memory, process, and network policies at deployment. The remote adapters refuse plain HTTP except for explicit localhost tests. Remote transport is not yet a production multi-tenant API. See [ADR-018](docs/decisions/018-first-local-run-and-isolated-worker.md), [ADR-022](docs/decisions/022-sequential-recipe-execution.md), [ADR-024](docs/decisions/024-versioned-definition-storage.md), [ADR-032](docs/decisions/032-authenticated-remote-worker-transport.md), and [ADR-036](docs/decisions/036-remote-vector-capability-dispatch.md).

## Scope boundary

This repository is Tessellatum Foundry. It is an independent project with its own architecture, implementation, and lifecycle.


## Foundry application

The private Foundry application is in [viewer/product](viewer/product/README.md) and is deployed through the `foundry-product-viewer` Vercel project. It uses the Core owner identity and private Storage, with one network-denied Vercel Sandbox per Route Intelligence run. Source datasets and immutable result reports are stored as private Core Artifacts; no new database schema or service-role key is required.

The first implemented domain workflow is `route-intelligence.network-baseline@1.0.0`. It measures WGS84 geodesic route lengths, stop-to-route alignment, route-corridor proximity and candidate stop proximity, and records the evidence limits. The application is deployed as a READY, SSO-protected Vercel Preview. The runtime snapshot is configured for Preview only; production promotion remains gated on authenticated owner acceptance of sign-in, private upload, sandbox execution and result retrieval.
