# Tessellatum Foundry

Tessellatum Foundry is being developed as infrastructure for describing, composing, executing, validating, and reproducing spatial computations across compatible engines and execution environments.

The repository follows a contracts-first implementation sequence. The first milestone is a dependable, auditable spatial computation system—not a general-purpose GIS application and not an AI demo.

## Current status

- [x] Repository and architectural decision register established.
- [x] Core domain contracts drafted as JSON Schema.
- [x] JSON Schema validator and Recipe graph semantic validator implemented with CI tests.
- [x] Spatial metadata, CRS and measurement-unit validation implemented.
- [x] Engine-independent vector.buffer contract and shared request validator implemented.
- [~] Provider-neutral network.route@1.0.0, OpenRouteService adapter, independent route critic, dual-output Run/Artifact lifecycle, provider provenance, Recipe integration, and a bounded authenticated application HTTP API are implemented on feature branches; live provider coverage and production deployment remain unverified.
- [x] Independent Shapely and PostGIS vector.buffer implementations pass shared geometry conformance.
- [x] Canonical Capability registry and conformance-gated implementation registry implemented.
- [x] Immutable versioned Cell and Recipe definition storage implemented.
- [x] Local Docker execution path for one vector.buffer Geo-Cell implemented and integration-tested.
- [x] Sequential Recipe runner resolves upstream Runs to immutable Artifacts and preserves node lineage.
- [x] Installed distribution packages schemas, Capability contracts, and implementation manifests, including network.route and its OpenRouteService adapter.
- [~] Execution/output validation and operation-specific methodological evidence are implemented for vector.buffer and vector.reproject. Rights provenance evidence records declarations and lineage without inferring permission. Analytical suitability, area-of-use/accuracy review, and authoritative rights/security policy evaluation remain outstanding.
- [~] Recipe orchestration dispatches through exact capability-version runner registrations. vector.buffer@1.0.0 and vector.reproject@1.0.0 now have separate Run services and isolated local Docker workers; a mixed-capability sequential Recipe is integration-tested. Parallel scheduling remains outstanding.
- [~] Authenticated HTTPS remote worker adapter and HTTP execution service implemented; deployment hardening and end-to-end remote Run conformance remain outstanding.
- [~] Initial raster capability (band statistics) is under review; kernel/critic and packaging exist on a feature branch, but CI verification and Run/Artifact/Recipe integration remain outstanding.
- [x] Dependency-free read-only Recipe DAG viewer implemented.
- [x] Deterministic execution cache with immutable output reuse and parameter-based invalidation implemented; cache reuse requires current complete output-validation evidence.
- [~] Local Python SDK and a single-service-token network.route HTTP API are implemented on feature branches; multi-tenant identity, per-user quotas, generated client SDK, and production ingress/deployment remain outstanding.
- [~] Gazette route reconstruction pilot includes source-text-preserving parsing, waypoint reconstruction, authenticated HTTP tests, source audit, and conservative road-name candidate matching. Live Nairobi source acquisition and live Render authenticated request remain outstanding.
- [~] Conversational spatial operations: existing `vector.buffer` and `vector.reproject` capabilities are now composed by a professional-default buffer planner. Geographic input fitting one WGS84 UTM zone receives a reproject → buffer → reproject plan; ambiguous extents fail closed. Planning is tested, but a conversational API/ChatGPT connector and end-to-end remote execution are not yet implemented.
- [~] Live OSM and OSINT evidence integration: [ADR-047](docs/decisions/047-live-osm-and-osint-evidence-integration.md) accepted; bounded current Overpass acquisition now has immutable raw/derived Foundry Artifact archival and a source-neutral evidence-record schema/store for sources, acquisitions, observations, claims, assessments and change events. Mocked transport, archive and evidence lineage tests are added; CI verification is pending. Bulk PBF ingestion, external object storage, live source coverage, corroboration and change detection remain outstanding.

Items are marked complete when implementation and corresponding tests are present. Runtime and CI verification are reported separately.

## Conversational spatial operations

Foundry's registered `vector.buffer` and `vector.reproject` capabilities can be planned from a simple request. The initial [conversational spatial operations guide](docs/guides/conversational-spatial-operations.md) describes professional defaults, CRS handling, human-review triggers and the future secured ChatGPT/RouteTool integration. `plan_vector_buffer` plans a geographic-input reproject → buffer → reproject chain when one WGS84 UTM zone covers the full extent; it does not execute the Run. See [ADR-049](docs/decisions/049-conversational-spatial-operations.md).

## Python SDK

The local SDK is the first convenience interface over the canonical contracts. It registers exact runners for vector.buffer and vector.reproject; an optional provider-backed network.route runner can be supplied explicitly. Install the Shapely extra for host-side output validation, then use an explicit persistent directory. The vector capabilities use isolated Docker workers by default:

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

Pass `reproject_worker` to override the default reprojection worker; the original `worker` argument remains the vector.buffer worker for compatibility. Pass `network_route_worker=OpenRouteServiceAdapter(api_key=os.environ['OPENROUTESERVICE_API_KEY'])` to enable provider-backed routing. Supply the key from a secret manager or environment variable; do not put credentials in a Geo-Cell, manifest, source file, or Artifact. Routing makes an outbound request to OpenRouteService from the configured Python process and is not an isolated Docker worker. The provider adapter is nondeterministic, is not cached, and fails closed on provider errors or invalid/incomplete outputs. Its test suite uses a mocked transport; live coverage and production readiness remain unverified. The facade also exposes `store_artifact`, `get_run`, `list_recipe_runs`, `get_artifact`, `get_validation_report`, and `read_artifact`. The latter verifies the Artifact checksum. This is a local SDK, not an authenticated network API or multi-tenant service. See [ADR-025](docs/decisions/025-local-python-sdk.md).

See [Network routing guide](docs/guides/network-routing.md) for the provider-backed route adapter and two-output Run lifecycle. See [Network route HTTP API](docs/guides/network-route-http-api.md) for the trusted application-backend boundary. The first API uses one service token and is not a public multi-tenant service. See [Network route API deployment](docs/deployment/network-route-api.md) for the temporary Render smoke-test Blueprint, limitations, and production prerequisites.

## Read-only Recipe viewer

Open [viewer/index.html](viewer/index.html) in a browser, then paste a canonical Recipe JSON document or select it from disk. The viewer renders exact Geo-Cell references, directed port dependencies, topological depth, and declared outputs. It is a read-only projection: it does not edit or execute a Recipe and does not replace Foundry's validators. See [viewer documentation](viewer/README.md) and [ADR-028](docs/decisions/028-read-only-recipe-viewer.md).

## Start here

1. [Project vision](docs/PROJECT_VISION.md) — the long-term Tessellatum ambition and how Foundry contributes to it.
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

The Validation Report is a separate evidence object. Implementations are registered separately from Capability contracts. Rights declarations are preserved through vector transformations and linked to their source Artifact; a recorded licence is not treated as proof of permission. See [ADR-038](docs/decisions/038-rights-provenance-evidence.md). Methodological reports distinguish enforceable operation semantics from suitability questions that require analytical purpose, area of interest, and accuracy tolerance. Reprojection reports capture the worker-reported PROJ operation, pipeline definition, accuracy, and area of use from the pinned runtime that performed the transformation. These are execution records, not independent cryptographic attestations. See [ADR-039](docs/decisions/039-methodological-evidence.md), [ADR-042](docs/decisions/042-reprojection-operation-evidence.md), and [ADR-043](docs/decisions/043-reprojection-area-of-use-coverage.md).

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

`vector.reproject@1.0.0` is the second registered vector operation. Its Shapely/pyproj kernel accepts an explicit source CRS from Artifact metadata and an explicit target CRS parameter, uses x/y axis order, rejects ballpark coordinate operations, preserves feature IDs/properties and geometry types, and fails closed on invalid or non-finite geometries. It deliberately does not repair geometry, densify edges, clip, or split antimeridian crossings. See [ADR-033](docs/decisions/033-vector-reproject-crs-semantics.md), [ADR-035](docs/decisions/035-vector-reproject-run-integration.md), and [ADR-037](docs/decisions/037-reprojection-cache-evidence.md).

## Network routing capability

`network.route@1.0.0` defines a provider-neutral contract for routing through ordered WGS84 stops. It produces network-derived route geometry and ordered leg metrics, declares neutral travel profiles and objectives, and fails closed on partial routes, unsupported constraints, missing stops, or synthetic straight-line fallbacks. Because provider network data and service conditions can change, v1 is explicitly nondeterministic and non-cacheable. The first provider-backed implementation is an OpenRouteService adapter with an independent route critic, dual-output Run/Artifact lifecycle, provider provenance, and Recipe runner. Tests use mocked provider transport; live coverage, account access, licensing, and production readiness remain unverified. See [the routing guide](docs/guides/network-routing.md) and [ADR-045](docs/decisions/045-provider-neutral-network-routing.md).

## Gazette reconstruction and OSINT

Foundry's Gazette pilot reconstructs routes from Gazette text without silently completing missing instructions. It includes a source audit and exact road-name candidate resolver, but does not yet ingest a live Nairobi network. See [Nairobi Gazette network input](docs/guides/nairobi-gazette-network-input.md).

The first current OSM acquisition primitive is implemented at `tessellatum_foundry.sources.openstreetmap.acquire_current_roads`. `OpenStreetMapArtifactArchive` persists the exact raw response, derived road GeoJSON, restriction relations and an acquisition manifest through the immutable content-addressed Artifact store. The `evidence-record.schema.json` contract and `EvidenceRecordStore` establish immutable source, acquisition, observation, claim, assessment and change-event records. These are local filesystem adapters, not yet remote object storage or a live OSINT collector service. See [Nairobi Gazette network input](docs/guides/nairobi-gazette-network-input.md) and [ADR-047: Live OSM and OSINT evidence integration](docs/decisions/047-live-osm-and-osint-evidence-integration.md).

## First capability: vector.buffer

`vector.buffer@1.0.0` supports Point, MultiPoint, LineString, MultiLineString, Polygon and MultiPolygon inputs. It requires an explicit projected measurement CRS equal to the input CRS, rejects invalid input geometries rather than repairing them, and returns valid Polygon/MultiPolygon outputs while preserving feature IDs and properties. Its first two independent realizations are Shapely and PostGIS; both use the same semantic request validator. The conformance claim is limited to the declared contract and tested cases/tolerances; it does not imply byte-identical geometry encodings.

## Canonical runtime data

Canonical JSON Schemas, Capability contracts, and implementation manifests are packaged under `share/tessellatum-foundry/`. The runtime resolves them from the source checkout during development or from the Python installation data prefix when installed as a distribution. CI verifies this through an isolated non-editable install.

## Versioned definitions and local execution

Geo-Cells and Recipes are stored separately from Artifacts in an immutable, schema-validated definition store. A definition ID/version cannot be overwritten with different content or creator provenance. Each record carries a SHA-256 integrity checksum.

The sequential Recipe runner composes registered capabilities in deterministic topological order. Each Run snapshots exact contracts, inputs, implementation manifests and runtime identity. Workers execute in isolated Docker containers with resource limits. Failed nodes stop downstream scheduling without rewriting successful upstream Runs. General parallel scheduling and additional capability families remain future work. Remote adapters and the authenticated worker service are not yet a production multi-tenant API.

## Scope boundary

This repository is Tessellatum Foundry. It is an independent project with its own architecture, implementation, and lifecycle.
