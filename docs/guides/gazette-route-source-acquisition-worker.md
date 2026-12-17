# Route-scoped Gazette source acquisition stage

The trusted worker runtime has two separate, route-scoped source stages: `place_gazetteer_acquisition` and `source_acquisition`. The first acquires exact named place candidates; the second acquires route-specific roads and restrictions. Compose both with the route-input and review-gate handlers:

```python
from tessellatum_foundry.execution import create_gazette_stage_handlers
from tessellatum_foundry.api.worker_runtime import (
    create_tenant_scoped_gazette_stage_executor,
)

handlers = create_gazette_stage_handlers(
    overpass_transport=deployment_overpass_transport,
    geocoder_transport=deployment_nominatim_transport,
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

## Place gazetteer acquisition

The stage accepts the parsed route without requiring a stop-coordinate Artifact.
For source-first Jobs it geocodes only the named origin and destination with
Nominatim, retaining all ranked terminal candidates and their raw response
provenance. If the Gazette source identifies Kenya, the lookup is country-filtered
to `ke`. Both terminals must resolve before route-scoped OSM acquisition can
continue.

The two provisional terminal points define a bounded WGS84 extent. The stage
then makes one exact-name Overpass query for the origin, destination, junction
and landmark names inside that extent. It archives both providers' raw
responses, acquisition manifests, candidate FeatureCollection and enriched
parsed route. Ways and relations use Overpass center points only as candidate
locations; no candidate is automatically approved.

A provisional stop Artifact is created from the terminal candidates so the
network-route worker can obtain a route-scoped road candidate. These points are
explicitly marked `provisional_unreviewed`; they are not accepted route geometry
or a substitute for analyst review. Existing RouteTool stop features remain
supported as optional user-supplied hints with separate provenance.

Nominatim is used for two individual terminal lookups per route, not bulk
geocoding. The adapter spaces uncached requests by at least one second and
caches responses in process memory for 24 hours. A durable cache adapter is
required before broad production use. Missing terminals, invalid provider
responses or an extent outside the bounded Overpass limits fail closed; the
workflow does not invent coordinates or silently expand to a city-wide extract.

