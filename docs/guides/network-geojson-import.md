# Preparing a candidate stop graph from GeoJSON

The authenticated `POST /v1/network/designs/prepare` endpoint converts a regional GeoJSON line network and stable stop points into a directed stop-to-stop distance graph. The importer nodes geometric intersections and snaps stops to nearby line segments.

## Input requirements

- A GeoJSON FeatureCollection of LineString or MultiLineString features.
- A GeoJSON FeatureCollection of 2–50 Point stops, each with a stable Feature `id` (or `properties.stop_id`).
- WGS84 longitude/latitude coordinates.
- Up to 1,000 line features and 5,000 explicit vertices.
- Network extent no larger than five degrees in either longitude or latitude; larger datasets should be tiled into regional imports.
- Stops must fall within the caller-selected snap tolerance (default 100 m, maximum 250 m) of a source line.
- A boolean `properties.one_way` on a line feature marks its coordinate order as the permitted direction. Omit or set false for bidirectional segments.

## Workflow

1. Submit the street/transport LineString FeatureCollection and stable stop Point FeatureCollection to `/v1/network/designs/prepare`.
2. Review stop snap distances, noded vertex count and unreachable directed stop pairs.
3. Send returned `stops` and `links` to `/v1/network/designs/preview` with terminal pairs, required stops and prohibited links.
4. Review candidate sequences and submit selected ordered stop points to `/v1/network/routes` for provider-derived geometry and leg metrics.

## Python usage

```python
from tessellatum_foundry.planning.network_import import prepare_stop_graph

prepared = prepare_stop_graph(
    network_geojson,
    stop_points_geojson,
    snap_tolerance_m=75,
)
```

## Interpretation limits

- Intersections are noded in a local azimuthal-equidistant projection. This is suitable for bounded regional datasets, not continental or global networks.
- Stops snap to the nearest line segment. In dense or parallel-road environments, proximity alone may select the wrong carriageway or access side; inspect snap results and provide pre-cleaned stop/network data.
- Link costs are WGS84 geodesic segment distances, not travel times, traffic estimates or verified road costs.
- Direction is read only from a boolean `one_way` property and follows source coordinate order. Other provider-specific direction conventions are not inferred.
- No access restrictions, turn restrictions, pedestrian transfer paths, service availability, demand, capacity, or licensing rights are inferred.
- Each directed stop-to-stop link includes the contributing source feature IDs. Keep dataset-level source identifiers, versions, licences, extraction dates and attribution with the submitted project.

For production transport-network work, prepare authoritative, access-filtered source data and review all snap and topology diagnostics before using candidate corridors for operational decisions.
