# Bura-Sisal temporal flood screening — 15 December 2026

This folder contains the reproducible outputs of the first completed 30-day
Sentinel-1 RTC flood-screening run for the Bura-Sisal study area.

## Acquisition and processing record

- Period: 15 November 2026 to 15 December 2026 (end-exclusive).
- Sensor/product: Sentinel-1 RTC gamma-nought, VH polarization.
- Orbit: ascending, relative orbit 57.
- Acquisitions: 18 November, 30 November, and 12 December 2026.
- Analysis grid: 90 m, EPSG:32737.
- Composite: median.
- Terrain: Copernicus DEM GLO-30; D8-derived TWI-like index.
- Fixed VH threshold: -15.0 dB (provisional).
- Adaptive threshold: terrain-adjusted, with the AOI 75th-percentile TWI threshold.

## Outputs

- `bura-sisal-flood-screening.gpkg`: both fixed-threshold and TWI-adaptive
  candidate polygons, with model and processing attributes.
- `bura-sisal-flood-screening.run.json`: run-level summary and model statistics.
- `change/bura_sisal_vh_by_acquisition.tif`: three-band VH backscatter stack.
- `change/bura_sisal_vh_first_to_last_delta.tif`: 12 Dec minus 18 Nov VH delta.
- `change/bura_sisal_change_summary.json`: acquisition and delta statistics.
- PNG figures: classification map, acquisition stack, first-to-last change map,
  and method comparison chart.
- `research-summary.json`: concise structured record for paper and slide work.

## Initial results

| Method | Candidate polygons | Candidate area |
|---|---:|---:|
| Fixed threshold | 122 | 122,740.92 ha |
| TWI-adaptive | 135 | 128,349.36 ha |

The adaptive classification adds 5,608.44 ha (4.57%) relative to the fixed
threshold result. This is a difference between screening methods, not a
measured increase in flooded area.

The first-to-last VH delta has a median of approximately -0.058 dB across
476,324 paired valid pixels; its 10th and 90th percentiles are approximately
-2.464 dB and +1.725 dB. Backscatter change alone is not proof of flooding.

## Scientific status and limitations

These outputs are exploratory screening products, not validated flood extent.
No independent flood reference dataset has been used. Forest and permanent-water
masks are not yet wired into the Python end-to-end runner. The DEM-derived
TWI-like index is not numerically interchangeable with the Hydrography90m CTI
used in the original GEE script. The original GEE polygon export has no reliable
date-range metadata, so a like-for-like temporal comparison is still pending.

Do not present candidate area as observed inundation area. Any paper or slide
must identify the period, sensor, orbit, spatial resolution, threshold status,
and validation limitations.
