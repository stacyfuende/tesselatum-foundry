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



## Road source-acquisition stage

The worker first executes `network.route@1.0.0` and acquires the exact OSM
way IDs returned in provider provenance, together with restriction relations
and their member ways. This preserves the routing provider's proposed path as
one candidate source.

It then independently extracts Gazette road-name instructions and performs a
second bounded Overpass query for exact `highway` ways tagged with those names
(`name`, `name:en`, `official_name`, `alt_name`, or `ref`) inside the
terminal-derived WGS84 extent. This makes roads named in the Gazette available
for review even when they are not on the routing provider's preferred path.

The two acquisitions are deduplicated by OSM way ID while their raw responses
and manifests remain separately identifiable. Gazette-name matches are marked
as unreviewed candidates; neither provider geometry nor name matches are
silently selected. If no exact Gazette-name candidate is found, the instruction
remains unresolved. OSM geometry and tags do not prove legal bus access or
current operational status, and restriction coverage remains a review
requirement.

Provider route acquisition is limited to 500 exact way IDs. Gazette road-name
acquisition is limited to 30 names per route section. Overpass calls use HTTPS,
a validated terminal-derived extent, bounded response size and request timeout.
Tests use injected transports and do not contact public Overpass.

Gazette road-name matching also expands common road suffix abbreviations
(e.g. `St.` to `Street`, `Rd` to `Road`, and `Ave` to `Avenue`) while
retaining exact normalized-name matching. The named-road query also retrieves
turn-restriction relations referencing those ways and their member ways.
Restriction-support ways are archived as evidence but are not offered as
Gazette route candidates unless they independently match a Gazette road name.
