# Preparing a candidate stop graph from GeoJSON

The optional graph-preparation primitive converts an explicitly connected GeoJSON line network and a set of stable stop points into directed stop-to-stop distance links. The result can be submitted to the authenticated `POST /v1/network/designs/preview` endpoint.

## Input requirements

- A GeoJSON FeatureCollection of LineString or MultiLineString features.
- A GeoJSON FeatureCollection of 2–50 Point stops, each with a stable Feature `id` (or `properties.stop_id`).
- WGS84 longitude/latitude coordinates.
- Up to 1,000 line features and 5,000 explicit vertices.
- Stops must fall within the caller-selected snap tolerance (default 100 m, maximum 250 m) of an explicit network vertex.
- A boolean `properties.one_way` on a line feature marks its coordinate order as the permitted direction. Omit or set false for bidirectional segments.

## Python usage

```python
from tessellatum_foundry.planning.network_import import prepare_stop_graph

prepared = prepare_stop_graph(
    network_geojson,
    stop_points_geojson,
    snap_tolerance_m=75,
)

design_request = {
    "stops": prepared["stops"],
    "links": prepared["links"],
    "terminal_pairs": [
        {"origin_stop_id": "terminal-a", "destination_stop_id": "terminal-b"}
    ],
    "required_stop_ids": ["central"],
}
```

Pass `design_request` to `/v1/network/designs/preview`. Review its candidate sequence and diagnostics, then send each candidate's ordered stop points to `/v1/network/routes` for provider-derived geometry and leg metrics.

## Interpretation limits

This is deliberately a conservative first import path, not a complete road-network topology engine:

- Only identical explicit line vertices are connected. Geometric crossings are not automatically noded.
- Stops snap to explicit vertices, not to arbitrary positions along line segments.
- Segment costs are WGS84 geodesic distances, not travel time, road distance validation, or traffic estimates.
- Direction is read only from a boolean `one_way` property; other provider-specific direction conventions are not inferred.
- It does not establish pedestrian access, legal access, service availability, capacity, demand, interchange quality, or data licensing.
- A missing connection remains missing; the importer does not bridge gaps based on proximity.

For production transport-network work, prepare and validate topology upstream (including intersection noding, access restrictions, directionality, and authoritative source attribution) before using the graph for corridor design.
