"""End-to-end AOI runner for Sentinel-1 RTC + Copernicus DEM flood screening."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds

from acquisition import search_copernicus_dem, search_sentinel1_rtc, temporal_composite
from flood_model import FloodConfig, run_model
from terrain import terrain_wetness_index


def make_analysis_grid(bbox: list[float], resolution_m: float = 30.0):
    """Build a metre-based UTM grid for a WGS84 bbox."""
    west, south, east, north = bbox
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("Invalid WGS84 bbox")
    zone_w = int((west + 180) // 6) + 1
    zone_e = int((east + 180) // 6) + 1
    lat = (south + north) / 2
    if zone_w != zone_e or abs(lat) >= 84:
        epsg = 6933
    else:
        epsg = (32600 if lat >= 0 else 32700) + zone_w
    crs = f"EPSG:{epsg}"
    left, bottom, right, top = transform_bounds("EPSG:4326", crs, *bbox, densify_pts=21)
    width = max(1, math.ceil((right - left) / resolution_m))
    height = max(1, math.ceil((top - bottom) / resolution_m))
    transform = from_origin(left, top, resolution_m, resolution_m)
    return crs, transform, width, height, resolution_m


def read_dem_mosaic(assets: list[dict[str, str]], *, crs: str, transform,
                    width: int, height: int) -> np.ndarray:
    """Mosaic DEM COG assets on the analysis grid, preserving nodata."""
    total = np.zeros((height, width), dtype=np.float64)
    count = np.zeros((height, width), dtype=np.uint16)
    for asset in assets:
        with rasterio.open(asset["href"]) as src:
            with WarpedVRT(src, crs=crs, transform=transform, width=width,
                           height=height, resampling=Resampling.bilinear) as vrt:
                tile = vrt.read(1, masked=True, out_dtype="float32")
                values = np.asarray(tile.filled(np.nan), dtype=np.float64)
                valid = np.isfinite(values)
                total[valid] += values[valid]
                count[valid] += 1
    dem = np.full((height, width), np.nan, dtype=np.float32)
    valid = count > 0
    dem[valid] = (total[valid] / count[valid]).astype(np.float32)
    if not valid.any():
        raise RuntimeError("DEM tiles did not overlap the analysis grid.")
    return dem


def run_aoi(
    bbox: list[float],
    start: str,
    end_exclusive: str,
    output_path: str | Path,
    *,
    polarization: str = "vh",
    orbit_state: str | None = "ascending",
    relative_orbit: int | None = None,
    composite_mode: str = "median",
    resolution_m: float = 30.0,
    backscatter_threshold_db: float | None = None,
    config: FloodConfig | None = None,
    twi_threshold: float | None = None,
) -> dict:
    """Search, acquire, derive terrain wetness, classify and write a GPKG.

    This first complete runner intentionally has no silent forest/permanent-
    water masks: those optional ancillary rasters must be supplied by a
    subsequent validated mask-source adapter.
    """
    if backscatter_threshold_db is None:
        raise ValueError("Supply a calibrated RTC backscatter threshold in dB; the GEE GRD threshold is not assumed to transfer.")
    base_config = config or FloodConfig()
    crs, transform, width, height, cell = make_analysis_grid(bbox, resolution_m)
    scenes = search_sentinel1_rtc(
        bbox, start, end_exclusive, polarization=polarization,
        orbit_state=orbit_state, relative_orbit=relative_orbit,
    )
    radar, observation_count = temporal_composite(
        scenes, crs=crs, transform=transform, width=width, height=height,
        mode=composite_mode,
    )
    dem_assets = search_copernicus_dem(bbox)
    dem = read_dem_mosaic(dem_assets, crs=crs, transform=transform,
                          width=width, height=height)
    valid = np.isfinite(radar) & np.isfinite(dem)
    twi = terrain_wetness_index(dem, cell, valid)
    # Hydrography90m's CTI threshold cannot be transferred to this DEM-derived
    # index. Use an AOI-specific upper-quartile threshold unless calibrated.
    finite_twi = twi[np.isfinite(twi)]
    if finite_twi.size == 0:
        raise RuntimeError("No valid terrain wetness cells were produced.")
    effective_twi_threshold = (float(np.quantile(finite_twi, 0.75))
                               if twi_threshold is None else float(twi_threshold))
    # The model's CTI scale is set to 1 because this input is already TWI.
    model_config = FloodConfig(
        backscatter_threshold_db=float(backscatter_threshold_db),
        twi_threshold=effective_twi_threshold,
        high_twi_adjustment_db=base_config.high_twi_adjustment_db,
        cti_scale=1.0,
        min_area_m2=base_config.min_area_m2,
        morphology_radius_pixels=base_config.morphology_radius_pixels,
        exclude_forest=False,
        exclude_jrc_permanent_water=False,
        add_worldcover_water_bodies=False,
    )
    # Pass the derived TWI as cti_raw with unit scaling.
    result = run_model(
        radar, twi, transform=transform, valid=valid, config=model_config,
        metadata={
            "start_date": start,
            "end_date_exclusive": end_exclusive,
            "composite": composite_mode,
            "polarization": polarization.upper(),
            "orbit_state": orbit_state or "mixed",
            "relative_orbit": relative_orbit if relative_orbit is not None else -1,
            "scene_count": len(scenes),
            "dem": "Copernicus DEM GLO-30",
            "twi_method": "DEM-derived D8 ln(specific_catchment_area/tan_slope)",
            "twi_threshold": effective_twi_threshold,
            "twi_threshold_method": "user_calibrated" if twi_threshold is not None else "AOI_75th_percentile",
            "created_utc": datetime.now(timezone.utc).isoformat(),
        },
    )
    features = result["fixed_features"] + result["adaptive_features"]
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if features:
        gdf = gpd.GeoDataFrame(features, geometry="geometry", crs=crs).to_crs("EPSG:4326")
    else:
        gdf = gpd.GeoDataFrame({"model": [], "area_m2": []},
                               geometry=gpd.GeoSeries([], crs=crs), crs=crs).to_crs("EPSG:4326")
    gdf.to_file(output_path, layer="flood_screening", driver="GPKG", engine="pyogrio")
    return {
        "output": str(output_path),
        "crs": "EPSG:4326",
        "processing_crs": crs,
        "grid_shape": [height, width],
        "scene_count": len(scenes),
        "scene_ids": [s.item_id for s in scenes],
        "observation_count_mean": float(np.nanmean(observation_count)),
        "statistics": result["statistics"],
        "warning": "Screening result only; not validated flood extent. Forest and permanent-water masks are not yet wired.",
    }
