# Surface Water Mapping Worker

Private processing service for paid `surface-water-mapping` orders.

## Current processing contract
- Reads the paid order and queued fulfilment job from Supabase.
- Searches the public Element 84 Earth Search STAC catalogue for Sentinel-2 L2A scenes intersecting the order bbox.
- Selects the latest low-cloud scene per Sentinel-2 MGRS tile.
- Computes McFeeters NDWI from Sentinel-2 green and NIR bands, masks cloud/shadow/snow classes using SCL, and extracts candidate open-water polygons.
- Exports the customer's requested GeoPackage, GeoJSON, or Shapefile ZIP.
- Uploads to the private `tessellatum-private` Supabase Storage bucket.
- Marks the job and order `quality_check`. It does not send customer files or mark an order delivered.

## Required Render environment
- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`
- `WORKER_SHARED_SECRET` (random high-entropy value; never put it in browser code)

## Run
`uvicorn app:app --host 0.0.0.0 --port 8000`

## API
- `GET /health`
- `POST /jobs/{order_id}/run` with `Authorization: Bearer $WORKER_SHARED_SECRET`

The processing output is a candidate detection dataset, not proof of current water availability, water quality, depth, or storage volume. Optical cloud cover and acquisition date are recorded in the output metadata. This initial version uses one latest clear observation per MGRS tile; it is not a multi-season persistence analysis.
