# Temporal Sentinel-1 flood mapping (GEE reference)

This folder contains a Google Earth Engine Code Editor implementation of the
Sentinel-1 VH + Hydrography90m CTI/TWI-adaptive flood method supplied for
Tessellatum.

## Configuration

Edit the configuration block at the top of
`temporal_flood_mapping.js`:

- `AOI`: draw/import a geometry in the Code Editor, or replace it with an
  `ee.Geometry`. The script is not tied to Nairobi or any other city.
- `START` and `END_EXCLUSIVE`: user-selected temporal window. The end date is
  exclusive; use the day after the last desired date.
- `ORBIT_PASS`: ascending, descending, or `null`.
- `SELECTION_MODE`: `latest` preserves the original latest-scene approach;
  `median` creates a temporal median over the selected window.
- Threshold, TWI, exclusions, morphology, and minimum polygon area are
  configurable in the same block.

The script exports two GeoJSON layers for the same AOI and period:
fixed-threshold detections and TWI-adaptive detections. It prints polygon
counts and total mapped polygon area to support a like-for-like comparison.

## Method corrections and cautions

- The TWI-adaptive threshold uses
  `BACKSCATTER_THRESHOLD_DB + HIGH_TWI_THRESHOLD_ADJUSTMENT_DB` in high-TWI
  areas. Since the detection rule is backscatter less than threshold, adding
  0.8 dB makes the threshold less restrictive. Subtracting 0.8 dB would make
  it stricter.
- ESA WorldCover class 80 is labelled permanent water bodies, not a dedicated
  river network. Adding it back is disabled by default because it can restore
  water pixels that another mask excluded.
- The Hydrography90m CTI collection's scale factor and value distribution must
  be checked against the dataset documentation and sample statistics for the
  chosen AOI before interpreting the TWI threshold of 11 as validated.
- This is a radar-based water/inundation screening method, not ground truth.
  Radar shadows, urban geometry, vegetation, soil moisture, and acquisition
  geometry can affect detections.
- The `latest` mode selects the latest available scene in the chosen window.
  It does not by itself measure flood change. For event attribution, compare
  pre-event and event windows or use a validated time-series baseline.
- Polygon area is measured from the vector geometry, rather than assuming each
  output polygon is made of exactly 30 m pixels.

## Running

1. Open the script in the Earth Engine Code Editor.
2. Draw or import the AOI and set `AOI` to that geometry.
3. Set the requested start and end dates and other parameters.
4. Run the script and inspect the printed scene count, CTI/TWI statistics,
   polygon counts, and mapped areas.
5. Review both map layers and export tasks before using the results.

This is a GEE reference implementation. It does not alter or replace the
existing Sentinel-2 surface-water commerce worker, and it has not been
deployed as a production processing profile.
