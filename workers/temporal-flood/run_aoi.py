"""Run the temporal flood screening pipeline from a GeoJSON AOI.

The workflow publishes dated research outputs and supporting figures alongside each scheduled or manually triggered run.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import geopandas as gpd

from pipeline import run_aoi


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--aoi", required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end-exclusive", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--resolution-m", type=float, default=90.0)
    parser.add_argument("--composite", choices=("median", "latest"), default="median")
    parser.add_argument("--threshold-db", type=float, default=-15.0)
    parser.add_argument("--orbit", choices=("ascending", "descending", "mixed"), default="ascending")
    args = parser.parse_args()

    aoi = gpd.read_file(args.aoi)
    if aoi.empty or aoi.geometry.is_empty.any() or not aoi.geometry.is_valid.all():
        raise ValueError("AOI must contain valid, non-empty polygon geometry.")
    if aoi.crs is None:
        raise ValueError("AOI CRS is missing; expected EPSG:4326.")
    aoi = aoi.to_crs("EPSG:4326")
    geom = aoi.geometry.union_all()
    if geom.geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError("AOI must be a Polygon or MultiPolygon.")
    bbox = list(geom.bounds)

    result = run_aoi(
        bbox=bbox,
        start=args.start,
        end_exclusive=args.end_exclusive,
        output_path=args.output,
        resolution_m=args.resolution_m,
        composite_mode=args.composite,
        polarization="vh",
        orbit_state=None if args.orbit == "mixed" else args.orbit,
        backscatter_threshold_db=args.threshold_db,
    )
    result["aoi_file"] = str(Path(args.aoi))
    result["aoi_bounds_wgs84"] = bbox
    result["threshold_db"] = args.threshold_db
    result["threshold_status"] = "provisional screening threshold; requires local calibration"
    Path(args.output).with_suffix(".run.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
