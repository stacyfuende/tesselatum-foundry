# Gazette worker stage composition

The worker now has concrete handlers for all seven stages in
`GazetteRouteOperation`. Compose them with the tenant-scoped executor:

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

The `NetworkRouteWorker`, PostgreSQL connection factory, private runtime root,
and Overpass transport are deployment dependencies. The example does not
supply credentials or make a live network request by itself.

## Stage behavior

1. **route_candidate** — validates the route/direction pairing and 2–50 ordered,
   stable-ID WGS84 Point stops; verifies the exact WGS84 place gazetteer
   Artifact; archives the parsed direction and stops as immutable Artifacts.
2. **source_acquisition** — executes the registered `network.route@1.0.0`
   capability, extracts provider-returned OSM way IDs, and queries only those
   ways plus referencing restriction relations and their member ways. It
   archives raw response, derived roads, restrictions and acquisition
   manifest, then creates a direction-specific road review queue.
3. **road_review** — verifies the queue Artifact and pauses for an immutable,
   trusted analyst decision.
4. **place_review** — verifies the gazetteer Artifact, builds a place identity
   queue, and pauses. Selecting an identity and separately approving its
   coordinates as a geometry anchor are distinct decisions.
5. **reconstruction** — verifies decision snapshots and their parent queues,
   exact source Artifact checksums and acquisition lineage; builds geometry
   using only analyst-selected road features and separately approved terminal
   and intermediate place anchors. It archives candidate geometry and a
   reconstruction report.
6. **validation** — independently checks source coverage, approved place-anchor
   passage/order, derived-edge continuity and direction, bus-access evidence,
   and supported via-node turn restrictions from the exact paired source
   Artifacts. Incomplete restriction evidence remains a review requirement.
7. **report** — creates an immutable workflow summary linking the candidate,
   reconstruction report and validation report. Failed validation remains
   visible; workflow completion does not approve the route.

## Non-negotiable boundaries

- OSM acquisition is route-first, not a bulk Nairobi, metropolitan or
  country-wide download. Missing requested way IDs are not substituted.
- ORS geometry is a candidate route, not a Gazette-conforming route.
- OSM geometry and tags do not prove legal bus access or operational status.
- Missing Gazette instructions and unresolved roads/places are not inferred
  from the opposite direction or connected with invented geometry.
- Only explicit analyst decisions select road candidates and approve place
  anchors. No stage automatically approves a route.
- ODbL attribution and share-alike obligations must be assessed and preserved.

## Verification and deployment status

The source-acquisition tests use an injected fake Overpass transport; no live
Overpass request is made by CI. The full stage implementation is awaiting the
next full CI run. Production worker token verification, PostgreSQL/object-store
credentials, non-superuser RLS verification, live migrations and service
deployment remain separate deployment work. No live OSM acquisition or
production deployment is initiated by these handlers.
