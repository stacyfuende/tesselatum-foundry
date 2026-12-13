# Route-scoped Gazette source acquisition stage

The trusted worker runtime now has a concrete `source_acquisition` handler.
Compose it with the earlier route-input and review-gate handlers:

```python
from tessellatum_foundry.execution import create_gazette_stage_handlers
from tessellatum_foundry.api.worker_runtime import (
    create_tenant_scoped_gazette_stage_executor,
)

handlers = create_gazette_stage_handlers(
    overpass_transport=deployment_overpass_transport,
)
executor = create_tenant_scoped_gazette_stage_executor(
    connection_factory=trusted_postgres_connection_factory,
    runtime_root=private_runtime_root,
    handlers=handlers,
    network_route_worker=registered_ors_worker,
)
```

The deployment must inject a configured `NetworkRouteWorker` implementing
`network.route@1.0.0`. The Overpass transport is injectable and should be
replaced by a controlled, monitored provider adapter in deployment. Constructing
the handler does not itself make a network request.

## Stage behavior

1. Reads the exact stops Artifact created by `route_candidate` and verifies its
   checksum through the tenant-scoped ArtifactStore.
2. Executes the registered `network.route@1.0.0` capability and persists its
   Run and output Artifacts through the same tenant-scoped stores.
3. Reads OSM way IDs from the route Artifact's provider provenance. If no valid
   IDs are present, the stage fails closed before contacting Overpass.
4. Queries only those exact OSM way IDs, the restriction relations that
   reference them, and their member ways. It does not download a city or
   country extract.
5. Archives raw response bytes, derived road GeoJSON, restriction relations and
   an acquisition manifest as immutable Artifacts with ODbL rights and source
   lineage.
6. Resolves Gazette road names against the acquired network, builds the
   direction-specific analyst queue and archives it with exact source-road,
   restriction and manifest references.

The stage reports missing requested way IDs and leaves them unresolved. It
never substitutes nearby roads, selects candidates automatically, or approves
the route. ORS geometry remains a candidate. OSM geometry and tags are not
proof of legal bus access or operational status; incomplete restriction
coverage remains a review requirement.

## Configuration and limits

- The ORS worker must be explicitly injected into the tenant-scoped executor.
- The Overpass endpoint must use HTTPS; timeout is bounded to 1–120 seconds.
- The existing adapter limits exact way acquisition to 500 IDs and bounds raw
  response size.
- Tests use an injected fake transport; they do not contact public Overpass.
- The worker still needs concrete reconstruction, independent graph validation
  and report handlers before the complete workflow is runnable end to end.
