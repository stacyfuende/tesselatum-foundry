# AOI inputs

This directory contains study-area boundaries only. Derived detections and reference exports belong under `workers/temporal-flood/reference/` or run-specific output storage.

## Canonical input

- `bura-sisal-study-area.geojson` — Bura–Sisal study-area bounding polygon.
- Format: GeoJSON FeatureCollection containing Polygon or MultiPolygon geometry.
- CRS: WGS 84 longitude/latitude (EPSG:4326).
- Bounds: approximately 38.0116–38.6362° E, 3.7713–3.2696° S.

The current runner validates the polygon and uses its bounding box to construct a projected processing grid. This AOI is in Taita Taveta County, Kenya; it is not Nairobi.
