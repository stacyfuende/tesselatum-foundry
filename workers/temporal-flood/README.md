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
- RTC VV/VH measurements are linear power; the reader converts them to dB before classification.
- Terrain discovery uses the public Copernicus DEM GLO-30 STAC catalogue. GLO-30 is a DSM, not a bare-earth DTM; adapted or redistributed products require source attribution.
- Searches use AOI bbox and a half-open temporal interval, default to one orbit direction, and optionally filter relative orbit.
- RTC scenes are reprojected to a caller-supplied projected grid and composited as latest or temporal median, with valid-observation counts.
- `terrain.py` conditions the DEM, calculates D8 contributing area and derives a TWI-like index.

### Scientific caveats

1. RTC is used rather than raw GRD to avoid implementing radiometric terrain correction from scratch. Keep orbit geometry consistent.
2. Temporal median can suppress short-lived flood signals. Use latest or event-window composites for event analysis, and retain per-scene outputs for pre/event/post comparisons.
3. Copernicus GLO-30 is a DSM with vegetation/buildings and can distort local drainage.
4. DEM-derived TWI is not numerically interchangeable with Hydrography90m CTI. The AOI 75th percentile is an exploratory default, not a universal hydrological threshold.
5. Planetary Computer RTC is gamma-nought terrain-flattened backscatter, while the original GEE GRD threshold was applied to a different Sentinel-1 processing product. Do not assume the original -12.2 dB threshold transfers unchanged; calibrate it against representative scenes and reference data.
6. D8 is a transparent baseline. Flat resolution, stream burning, sink treatment and edge effects need validation for production hydrology.
7. Forest and permanent-water exclusion rasters are not yet wired into the end-to-end runner.
8. This pipeline has not yet been run against a real AOI. The runner and data adapters need live catalogue validation before production use.

Tests use synthetic rasters and mocked scene reads; they do not claim validation against satellite scenes. CI is configured in `.github/workflows/temporal-flood-tests.yml`.


## End-to-end runner

`pipeline.py` exposes `run_aoi(bbox, start, end_exclusive, output_path, ...)`. It searches RTC scenes and DEM tiles, creates a common UTM analysis grid, computes the selected radar composite and DEM-derived wetness surface, then writes fixed/adaptive polygon layers to a GeoPackage. By default it uses the AOI's upper-quartile TWI as an exploratory adaptive-zone threshold; pass a calibrated `twi_threshold` when available.

The end-to-end runner currently omits forest and permanent-water masks. It must not be treated as a validated flood product until thresholds, masks, terrain conditioning and real-scene outputs are reviewed.
