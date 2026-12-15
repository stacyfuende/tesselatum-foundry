"""Per-acquisition Sentinel-1 RTC stack and first-to-last change diagnostics."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.enums import Resampling

from acquisition import read_asset_on_grid, search_sentinel1_rtc
from pipeline import make_analysis_grid


def run(aoi_path: str, start: str, end_exclusive: str, output_dir: str,
        resolution_m: float = 90.0, orbit: str = "ascending") -> dict:
    aoi = gpd.read_file(aoi_path)
    if aoi.empty or aoi.geometry.is_empty.any() or not aoi.geometry.is_valid.all():
        raise ValueError("AOI must contain valid, non-empty polygon geometry.")
    if aoi.crs is None:
        raise ValueError("AOI CRS is missing.")
    geom = aoi.to_crs("EPSG:4326").geometry.union_all()
    if geom.geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError("AOI must be a Polygon or MultiPolygon.")
    bbox = list(geom.bounds)
    crs, transform, width, height, cell = make_analysis_grid(bbox, resolution_m)
    scenes = search_sentinel1_rtc(
        bbox, start, end_exclusive, polarization="vh",
        orbit_state=None if orbit == "mixed" else orbit,
    )
    # A first-to-last delta is meaningful only for a matched relative orbit.
    # Retain the most frequently represented relative orbit and require at
    # least two acquisitions; never silently compare different look geometries.
    orbit_counts = {}
    for scene in scenes:
        if scene.relative_orbit is not None:
            orbit_counts[scene.relative_orbit] = orbit_counts.get(scene.relative_orbit, 0) + 1
    if not orbit_counts:
        raise RuntimeError("STAC scenes have no relative-orbit metadata; matched-orbit change analysis is not possible.")
    selected_orbit = max(orbit_counts, key=orbit_counts.get)
    scenes = [scene for scene in scenes if scene.relative_orbit == selected_orbit]
    if len(scenes) < 2:
        raise RuntimeError(
            f"Only {len(scenes)} acquisition(s) found for relative orbit {selected_orbit}; "
            "at least two matched acquisitions are required for change analysis."
        )
    stack = []
    scene_records = []
    for scene in scenes:
        arr = read_asset_on_grid(
            scene.asset_href, crs=crs, transform=transform,
            width=width, height=height, resampling=Resampling.bilinear,
        )
        stack.append(np.asarray(arr.filled(np.nan), dtype=np.float32))
        scene_records.append({
            "item_id": scene.item_id,
            "acquired_utc": scene.acquired.isoformat(),
            "orbit_state": scene.orbit_state,
            "relative_orbit": scene.relative_orbit,
        })
    cube = np.stack(stack)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    profile = {
        "driver": "GTiff", "height": height, "width": width,
        "count": len(scenes), "dtype": "float32", "crs": crs,
        "transform": transform, "nodata": -9999.0,
        "compress": "deflate", "predictor": 3, "tiled": True,
    }
    stack_path = out / "bura_sisal_vh_by_acquisition.tif"
    with rasterio.open(stack_path, "w", **profile) as dst:
        for i, scene in enumerate(scenes, start=1):
            band = np.where(np.isfinite(cube[i - 1]), cube[i - 1], -9999.0)
            dst.write(band.astype(np.float32), i)
            dst.set_band_description(i, scene.acquired.strftime("%Y-%m-%d"))
            dst.update_tags(i, scene_id=scene.item_id,
                            orbit_state=scene.orbit_state or "unknown",
                            relative_orbit=str(scene.relative_orbit or "unknown"),
                            units="dB")
        dst.update_tags(
            polarization="VH", product="Sentinel-1 RTC gamma0",
            date_start=start, date_end_exclusive=end_exclusive,
            note="Each band is an individual acquisition in dB; no temporal compositing."
        )

    # First-to-last delta is only calculated where both endpoint acquisitions
    # have valid observations. Negative values indicate reduced backscatter.
    paired = np.isfinite(cube[0]) & np.isfinite(cube[-1])
    delta = np.full((height, width), -9999.0, dtype=np.float32)
    delta[paired] = cube[-1][paired] - cube[0][paired]
    delta_path = out / "bura_sisal_vh_first_to_last_delta.tif"
    delta_profile = {**profile, "count": 1, "nodata": -9999.0}
    with rasterio.open(delta_path, "w", **delta_profile) as dst:
        dst.write(delta, 1)
        dst.set_band_description(1, "last_minus_first_dB")
        dst.update_tags(
            first_acquisition=scene_records[0]["acquired_utc"],
            last_acquisition=scene_records[-1]["acquired_utc"],
            interpretation="Negative delta = lower VH backscatter in last acquisition; not by itself proof of flooding."
        )

    valid_delta = delta[paired]
    summary = {
        "aoi_file": aoi_path, "aoi_bounds_wgs84": bbox,
        "start_date": start, "end_date_exclusive": end_exclusive,
        "processing_crs": crs, "output_crs": crs,
        "grid_shape": [height, width], "resolution_m": cell,
        "polarization": "VH", "orbit_filter": orbit,\n        "matched_relative_orbit": selected_orbit,
        "scene_count": len(scenes), "scenes": scene_records,
        "stack_file": stack_path.name, "delta_file": delta_path.name,
        "paired_valid_pixel_count": int(paired.sum()),
        "delta_median_db": float(np.median(valid_delta)) if valid_delta.size else None,
        "delta_p10_db": float(np.quantile(valid_delta, 0.10)) if valid_delta.size else None,
        "delta_p90_db": float(np.quantile(valid_delta, 0.90)) if valid_delta.size else None,
        "warning": "First-to-last backscatter change is a screening diagnostic, not a flood map. Acquisition geometry, rainfall, soil moisture, vegetation, and land cover can also change VH backscatter."
    }
    (out / "bura_sisal_change_summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--aoi", required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--end-exclusive", required=True)
    p.add_argument("--output-dir", required=True)
    p.add_argument("--resolution-m", type=float, default=90.0)
    p.add_argument("--orbit", choices=("ascending", "descending", "mixed"), default="ascending")
    args = p.parse_args()
    print(json.dumps(run(args.aoi, args.start, args.end_exclusive,
                         args.output_dir, args.resolution_m, args.orbit), indent=2))


if __name__ == "__main__":
    main()
