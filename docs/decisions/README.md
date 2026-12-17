# Architecture Decision Register

This register records decisions that constrain Foundry's architecture. Each decision includes its status, context, decision, consequences, and alternatives.

| ID | Decision | Status |
|---|---|---|
| [001](001-five-concept-domain-model.md) | Separate the five domain concepts | Accepted |
| [002](002-geo-cell-is-computation-declaration.md) | Geo-Cell is computation declaration only | Accepted |
| [003](003-contract-first-api-and-viewer.md) | Canonical contracts/API; read-only viewer in v0.1 | Accepted |
| [004](004-control-compute-plane-and-workers.md) | Separate control/compute planes; local and remote workers | Accepted |
| [005](005-capability-contract-and-conformance.md) | Capability contract separate from implementations | Accepted |
| [006](006-optional-planner-boundary.md) | Planner is optional and outside execution core | Accepted |
| [007](007-json-schema-and-semantic-validation.md) | JSON Schema plus semantic validation | Accepted |
| [008](008-cell-bindings-and-recipe-edges.md) | Explicit cell bindings mirrored by Recipe edges | Accepted |
| [009](009-versioned-schema-identifiers.md) | Stable versioned schema identifiers | Accepted |
| [010](010-validation-report-subject-identity.md) | Validation reports identify runs by run ID, not version | Accepted |
| [011](011-python-toolchain-and-package-layout.md) | Python 3.11+ src-layout and validation toolchain | Accepted |
| [012](012-unique-cell-version-per-recipe.md) | Each Recipe contains a cell version at most once | Accepted |
| [013](013-single-binding-per-input-port-v0.1.md) | One binding per named input port in v0.1 | Accepted |
| [014](014-retries-create-new-run-attempts.md) | Retry creates a new Run; prior attempt stays terminal | Accepted |
| [015](015-spatial-metadata-validation.md) | Spatial metadata and pre-execution CRS/unit validation | Accepted |
| [016](016-first-executable-capability-vector-buffer.md) | First executable capability and explicit planar buffer semantics | Accepted |
| [017](017-shared-buffer-validation-and-postgis-conformance.md) | Shared request validation and independent PostGIS conformance | Accepted |
| [018](018-first-local-run-and-isolated-worker.md) | First local Run path and isolated worker | Accepted |
| [019](019-vector-buffer-worker-protocol.md) | Separate worker protocol from Docker adapter | Accepted |
| [020](020-implementation-conformance-gate.md) | Gate execution on registered implementation conformance | Accepted |
| [021](021-package-canonical-runtime-data.md) | Package canonical schemas and runtime manifests | Accepted |
| [022](022-sequential-recipe-execution.md) | Sequential Recipe execution as correlated cell Runs | Accepted |
| [023](023-canonical-capability-registry.md) | Resolve execution against canonical Capability contracts | Accepted |
| [024](024-versioned-definition-storage.md) | Immutable versioned Cell and Recipe storage | Accepted |
| [025](025-local-python-sdk.md) | Small local Python SDK composition root | Accepted |
| [026](026-implementation-manifest-checksum.md) | Snapshot implementation manifest integrity in each Run | Accepted |
| [027](027-run-provenance-immutability.md) | Make Run provenance immutable across state transitions | Accepted |
| [028](028-read-only-recipe-viewer.md) | Provide a dependency-free read-only Recipe DAG viewer | Accepted |
| [029](029-cache-validation-evidence.md) | Require current complete validation evidence for cache reuse | Accepted |
| [030](030-capability-runner-dispatch.md) | Dispatch Recipe nodes through exact Capability runner registrations | Accepted |
| [031](031-stable-run-creation-order.md) | Preserve Run creation order independently of timestamp precision | Accepted |
| [032](032-authenticated-remote-worker-transport.md) | Authenticated HTTP transport for remote vector.buffer workers | Accepted |
| [033](033-vector-reproject-crs-semantics.md) | Explicit CRS transformation semantics for vector.reproject | Accepted |
| [034](034-shared-spatial-worker-identity.md) | Shared spatial worker identity with capability-specific execution contracts | Accepted |
| [035](035-vector-reproject-run-integration.md) | Integrate vector.reproject into immutable Run and Recipe lifecycle | Accepted |
| [036](036-remote-vector-capability-dispatch.md) | Remote worker service supports exact vector capability dispatch | Accepted |
| [037](037-reprojection-cache-evidence.md) | Shared output-critic evidence enables reprojection cache reuse | Accepted |
| [038](038-rights-provenance-evidence.md) | Preserve rights declarations and lineage without inferring permission | Accepted |
| [039](039-methodological-evidence.md) | Produce operation-specific methodological evidence without a generic quality score | Accepted |
| [040](040-buffer-arc-approximation.md) | Quantify buffer arc approximation and record shape semantics | Accepted |
| [041](041-buffer-arc-tolerance.md) | Declare a purpose-specific buffer arc approximation tolerance | Accepted |
| [042](042-reprojection-operation-evidence.md) | Capture the actual PROJ operation selected by the worker | Accepted |
| [043](043-reprojection-area-of-use-coverage.md) | Compare geographic input extents with operation area of use | Accepted |
| [045](045-provider-neutral-network-routing.md) | Define provider-neutral network routing semantics and conformance boundary | Accepted |
| [047](047-live-osm-and-osint-evidence-integration.md) | Integrate current OSM and source-neutral OSINT evidence | Accepted |
| [048](048-human-in-the-loop-gazette-route-reconstruction.md) | Generate Gazette route networks with analyst review | Accepted |
| [049](049-conversational-spatial-operations.md) | Invoke spatial capabilities conversationally with professional defaults | Accepted |
| [050](050-route-first-selective-osm-acquisition.md) | Acquire only OSM ways referenced by candidate routes, with targeted expansion | Accepted |
| [051](051-durable-asynchronous-spatial-jobs.md) | Persist long-running spatial orchestration as durable Jobs separate from compute Runs | Accepted for implementation |
| [052](052-trusted-application-principal-for-jobs.md) | Resolve Job ownership from trusted application identity | Accepted for implementation |
| [053](053-durable-idempotency-for-stage-effects.md) | Enforce receiver-side idempotency for external workflow effects | Accepted for implementation |

A decision may be superseded only by a new decision record that explains the change. Do not silently edit an accepted decision to reverse its meaning.
| [062](062-project-defined-workflows-and-application-boundaries.md) | Projects define workflows; applications own their experience | Proposed |
| [063](063-maintenance-expired-lease-quarantine.md) | Quarantine expired worker leases without automatic replay | Implemented; CI verification pending |\n| [064](064-signed-analyst-stage-effect-reconciliation.md) | Resolve uncertain provider effects through signed, evidence-bound analyst decisions | Implemented; API integration and CI verification pending |
