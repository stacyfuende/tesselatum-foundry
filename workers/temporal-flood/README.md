# Temporal Flood Model — Python core

A standalone Python translation of the Sentinel-1 VH + Hydrography90m CTI/TWI-adaptive GEE screening logic. This is a separate capability; it does not replace the paid Sentinel-2 surface-water worker.

## Processing contract

- Inputs: co-registered Sentinel-1 backscatter in dB, raw Hydrography90m CTI, optional forest, JRC occurrence, WorldCover-water and validity masks.
- Converts CTI with the source scale factor (`1e-8` by default).
- Produces fixed-threshold and TWI-adaptive classifications. High TWI raises the dB cutoff (default `-12.2` to `-11.4`), making the `< threshold` test more permissive.
- Applies forest and JRC permanent-water exclusions, optional WorldCover class-80 add-back, and the source script's focal-min/focal-max morphology (binary opening).
- Polygonizes on the input projected grid, measures geometry area in square metres, applies the minimum-area filter, and reports side-by-side statistics.

## Important input requirements

All rasters must be aligned to the same grid. The grid CRS must be projected in metres for polygon area measurements. Sentinel-1 backscatter must be calibrated dB, not raw digital numbers. CTI scaling and value distribution must be checked against the actual Hydrography90m source before interpreting results. Missing masks are not silently fabricated.

This repository contains the model core and automated tests, not yet a production data-ingestion adapter. The GEE collection IDs do not automatically translate into public STAC collection IDs; source discovery, orbit/granule mosaicking, terrain raster sourcing and exact temporal compositing must be validated separately before live AOI processing or deployment.

## Test

```bash
python -m pip install -r requirements.txt
pytest -q
```
