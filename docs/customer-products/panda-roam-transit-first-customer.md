# Panda Roam first-customer route product

## Product

**Nairobi Bus Route Network Standardization** prepares supplied Nairobi bus-route geometries for consistent mapping and later network analysis. The first version is deliberately a data-preparation product, not a route-discovery or public-transport network-analysis product.

The approved Foundry blueprint is
`nairobi-bus-route-network-standardization`. It accepts a GeoJSON
FeatureCollection declared as EPSG:4326 and produces route lines projected to
EPSG:32737. Route feature properties are preserved.

## Source contract

The source must contain real, sourced route geometries:

- Geometry type: `LineString` or `MultiLineString` only.
- Stable route identity: a non-empty `route_id` property by default. A different
  property name can be declared using `route_properties.route_id_field`.
- Coordinates: longitude, latitude (optional third coordinate permitted),
  with at least two positions in every line part.
- Every coordinate must be finite, within WGS 84 bounds, and inside the
  supported Nairobi intake envelope.
- Feature properties must be a JSON object.
- The request must explicitly declare source CRS EPSG:4326. Legacy embedded
  GeoJSON `crs` members are rejected.
- Current limits: 25 MiB and 100,000 features by default.

A Gazette notice or route register may establish route names, identifiers,
termini, licensing or legal provenance. Those records do not, by themselves,
establish the full spatial path of a route. Do not turn termini into invented
lines, snap routes to guessed roads, or treat schematic maps as survey-grade
geometry. Each line must be digitized or obtained from a documented source,
with source and method recorded in its feature properties or accompanying
provenance.

## Example request

```json
{
  "request_id": "panda-roam-routes-001",
  "job_type": "standardize_transit_routes",
  "product_name": "Panda Roam Nairobi bus routes",
  "source_file": {
    "file_name": "nairobi-bus-routes.geojson",
    "media_type": "application/geo+json",
    "coordinate_reference_system": {
      "authority": "EPSG",
      "code": 4326
    }
  },
  "audience": "Panda Roam transit data team",
  "decision_context": "Prepare sourced route lines for mapping and later network analysis.",
  "geographic_scope": "Nairobi metropolitan region",
  "route_properties": {
    "route_id_field": "route_id"
  }
}
```

## What this first version checks and delivers

- FeatureCollection structure and bounded source size/count.
- Permitted line geometry types, coordinate structure, finite values and
  geographic bounds.
- Presence of a stable route identifier.
- Source Artifact checksum, observed geometry types, feature count and bounds.
- Reprojection through the registered `vector.reproject` capability.
- Product acceptance, manifest and downloadable GeoJSON package through the
  existing Foundry customer-product pipeline.

## What it does not claim

This first version does not infer route paths, perform road snapping, determine
route direction, calculate graph connectivity, identify duplicate routes,
validate service frequency, or certify legal route alignment. Those require
separate evidence, capabilities and acceptance criteria. In particular,
successful reprojection is not proof that a route is topologically connected
or operationally accurate.

## Isolation and operating boundary

The product runs through Foundry's tenant runtime and artifact boundaries. It
does not require or modify Panda Roam's existing public database schema. Large
source and delivery objects belong in the configured object store; database
records remain metadata and references. The current filesystem runtime is a
development/pre-production adapter, not durable multi-host production storage.
