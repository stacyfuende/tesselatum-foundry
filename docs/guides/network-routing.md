# Provider-backed network routing

**Capability:** `network.route@1.0.0`  
**Initial implementation:** OpenRouteService Directions API v2  
**Status:** Implemented on `feat/network-route-capability-v1`; Full repository CI passes on `d97cab4dc544490ab90bc647b7880cbf3bd6bca2` (236 tests); live provider availability and geographic coverage must still be verified before external use.

## Configure the provider

The adapter is injected into `LocalFoundry`; credentials are not part of the Capability, Geo-Cell, Recipe, or implementation manifest. It uses the current HeiGIT-hosted OpenRouteService API base URL, `https://api.heigit.org/openrouteservice` (the former `api.openrouteservice.org` host was removed on 24 November 2026).

```python
import os
from pathlib import Path

from tessellatum_foundry import LocalFoundry
from tessellatum_foundry.capabilities.network_route import OpenRouteServiceAdapter

route_worker = OpenRouteServiceAdapter(
    api_key=os.environ["OPENROUTESERVICE_API_KEY"],
    timeout_seconds=30,
)

foundry = LocalFoundry(
    Path("./foundry-data"),
    network_route_worker=route_worker,
)
```

Set `OPENROUTESERVICE_API_KEY` through a secret manager or process environment. Never commit it, store it in a Geo-Cell parameter, or include it in Artifact metadata. The adapter makes outbound HTTPS requests from the configured Python process; it is a provider client, not a Docker-isolated worker.

## Prepare the stops Artifact

The input must be a GeoJSON FeatureCollection containing 2–50 Point features. Each feature needs a unique, stable string `id`; coordinates are WGS84 longitude/latitude in that order.

```python
import json

stops = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "id": "origin",
            "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
            "properties": {"label": "Origin"},
        },
        {
            "type": "Feature",
            "id": "destination",
            "geometry": {"type": "Point", "coordinates": [36.9000, -1.2500]},
            "properties": {"label": "Destination"},
        },
    ],
}

stops_artifact = foundry.store_artifact(
    artifact_id="project.stops",
    version="1.0.0",
    content=json.dumps(stops, allow_nan=False).encode("utf-8"),
    created_by="local-operator",
    media_type="application/vnd.tessellatum.spatial-feature-collection+json",
    format_name="Foundry Spatial Feature Collection JSON",
    spatial={
        "kind": "vector",
        "crs": {"authority": "EPSG", "code": 4326},
        "geometry_types": ["Point"],
    },
)
```

## Declare the Geo-Cell

The contract preserves the input stop order. Supported v1 profiles are `car`, `bicycle`, and `pedestrian`; objectives are `fastest` and `shortest`. A round trip returns to the first stop after visiting the others. Optional maximum distance and duration values are hard limits: exceeding either causes the Run to fail.

```python
route_media = "application/vnd.tessellatum.spatial-feature-collection+json"
legs_media = "application/vnd.tessellatum.network-route-legs+json"

cell = {
    "cell_id": "route-project-stops",
    "version": "1.0.0",
    "capability": {"capability_id": "network.route", "version": "1.0.0"},
    "inputs": {
        "stops": {
            "source": "artifact",
            "artifact": {
                "artifact_id": stops_artifact["artifact_id"],
                "version": stops_artifact["version"],
            },
        }
    },
    "parameters": {
        "travel_profile": "car",
        "objective": "fastest",
        "round_trip": False,
    },
    "output_contracts": {
        "route": {
            "data_kind": "vector",
            "media_types": [route_media],
            "crs": {"authority": "EPSG", "code": 4326},
            "geometry_types": ["LineString", "MultiLineString"],
        },
        "legs": {
            "data_kind": "table",
            "media_types": [legs_media],
        },
    },
}

foundry.register_cell(cell, created_by="local-operator")
```

## Compose it in a Recipe

A route Cell exposes two independently versioned output Artifacts: `route` for geometry and `legs` for per-leg distance and duration. Both can be connected to later Cells through normal Recipe output bindings.

```python
recipe = {
    "recipe_id": "project-route-products",
    "version": "1.0.0",
    "title": "Build route geometry and leg metrics",
    "nodes": [
        {
            "node_id": "route",
            "cell": {"cell_id": "route-project-stops", "version": "1.0.0"},
        }
    ],
    "edges": [],
    "declared_outputs": [
        {"name": "route_geometry", "node_id": "route", "output_port": "route"},
        {"name": "leg_metrics", "node_id": "route", "output_port": "legs"},
    ],
}

foundry.register_recipe(recipe, created_by="local-operator")
result = foundry.execute_recipe(
    recipe_id="project-route-products",
    version="1.0.0",
    actor_id="local-operator",
)

print(result.status, result.outputs)
```

## Validation and failure behavior

Before dispatch, Foundry validates the exact Capability and implementation versions, Artifact checksum and spatial declarations, input CRS, stop count, identifiers, geometry, and coordinate domains. The independent output critic checks:

- WGS84 route geometry and valid, non-empty line geometry;
- ordered occurrence of every requested stop along the geometry;
- continuity and order of MultiLineString parts;
- endpoint alignment within the explicit critic tolerance;
- exact leg count, stop identifiers, and sequence numbers;
- finite non-negative distance (metres) and duration (seconds);
- supplied maximum route distance and duration.

A successful Run records two output Artifacts, an output Validation Report, rights-lineage reports, provider identity/profile, provider request correlation, provider engine metadata, and the implementation manifest checksum. Rights reports record declarations and lineage; they do not grant legal permission.

Provider errors, unsupported profiles, incomplete responses, omitted stops, invalid geometry, and failed output checks do not become successful routes. The adapter does not substitute straight-line geometry or silently reorder stops. Routing is nondeterministic and caching is disabled.

## Important limitations

- The automated tests use an injected mock transport and mock worker. They do not call OpenRouteService or establish live account access.
- Provider coverage and graph quality vary by area, profile, and date. A successful API response is not proof that every road, path, restriction, or access condition is represented correctly.
- The current critic validates geometry, stop sequence, metrics, and declared constraints; it does not independently prove legal access, network completeness, traffic accuracy, or provider-data licensing.
- The adapter does not yet provide alternative-route selection, optimized waypoint reordering, matrix routing, traffic-aware constraints, or provider fallback.
- No live credentials, customer data, or production traffic are included in this implementation.

See [ADR-045](../decisions/045-provider-neutral-network-routing.md) for the provider-neutral contract decision.
