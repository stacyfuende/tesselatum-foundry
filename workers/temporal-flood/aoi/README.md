# Area of Interest (AOI) inputs

Place the boundary for the first real-data run in this folder.

## Accepted input

- Preferred format: GeoJSON (`.geojson` or `.json`).
- Geometry: one Polygon or MultiPolygon feature defining the study area.
- Coordinate reference system: WGS 84 longitude/latitude (EPSG:4326).
- Include a clear filename, for example `study-area.geojson`.
- Do not upload raster imagery or derived outputs here; this folder is for AOI boundary files only.

The temporal-flood pipeline currently accepts a bounding box. Once the AOI is added, it will be checked and converted to the pipeline's projected processing grid before the real-data run.
