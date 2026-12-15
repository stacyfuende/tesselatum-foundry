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


## Sentinel-1 acquisition and DEM terrain pipeline

- Sentinel-1 RTC discovery uses the Microsoft Planetary Computer STAC collection `sentinel-1-rtc`. The STAC API is public; assets are signed with `planetary-computer`.
- Terrain discovery uses the public Copernicus DEM GLO-30 STAC catalogue. GLO-30 is a DSM, not a bare-earth DTM; adapted or redistributed products require source attribution.
- Searches use AOI bbox and a half-open temporal interval, default to one orbit direction, and optionally filter relative orbit.
- RTC scenes are reprojected to a caller-supplied projected grid and composited as latest or temporal median, with valid-observation counts.
- `terrain.py` conditions the DEM, calculates D8 contributing area and derives a TWI-like index.

### Scientific caveats

1. RTC is used rather than raw GRD to avoid implementing radiometric terrain correction from scratch. Keep orbit geometry consistent.
2. Temporal median can suppress short-lived flood signals. Use latest or event-window composites for event analysis, and retain per-scene outputs for pre/event/post comparisons.
3. Copernicus GLO-30 is a DSM with vegetation/buildings and can distort local drainage.
4. DEM-derived TWI is not numerically interchangeable with Hydrography90m CTI. Do not carry over the GEE threshold of 11. Calibrate against training data or use standardized values.
5. D8 is a transparent baseline. Flat resolution, stream burning, sink treatment and edge effects need validation for production hydrology.
6. The acquisition module discovers DEM assets; DEM mosaicking/resampling and production AOI orchestration remain integration work.

Tests use synthetic rasters and mocked scene reads; they do not claim validation against satellite scenes.
