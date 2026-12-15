# GEE reference exports

This folder stores outputs exported from the original Google Earth Engine workflow for comparison and provenance. These are reference data, not AOI inputs and not verified ground truth.

## Current reference

- `gee-twi-adaptive-flood-candidates.geojson`: original file supplied as `Nairobi_flood_TWI_adaptive_latest.geojson`.
- 143 polygon features; stored `area_m2` attributes sum to 20,230,200 m² (2,023.02 ha).
- Coordinate bounds: 38.0116–38.6259° E, 3.7538–3.2720° S. These coordinates are in the Bura–Sisal/Taita Taveta study area, not Nairobi.
- The GeoJSON does not carry an acquisition period or Earth Engine task metadata. Retrieve those from the original GEE export task before asserting the date range.

Preserve the original geometries and attributes. Add a separate manifest for future exports rather than editing the source export.
