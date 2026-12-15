"""Raster-native translation of Tessellatum's GEE Sentinel-1/TWI flood model.

Inputs are co-registered rasters on one projected grid. Sentinel-1 input is
backscatter in dB; CTI input is the raw Hydrography90m band unless cti_scale
is changed. This module deliberately contains no GEE dependency.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from rasterio.features import shapes
from scipy import ndimage
from shapely.geometry import shape


@dataclass(frozen=True)
class FloodConfig:
    backscatter_threshold_db: float = -12.2
    twi_threshold: float = 11.0
    high_twi_adjustment_db: float = 0.8
    cti_scale: float = 1e-8
    min_area_m2: float = 500.0
    morphology_radius_pixels: int = 2
    exclude_forest: bool = True
    exclude_jrc_permanent_water: bool = True
    add_worldcover_water_bodies: bool = False


def _validate_same_shape(**arrays: np.ndarray) -> tuple[int, int]:
    shapes_ = {name: np.asarray(value).shape for name, value in arrays.items() if value is not None}
    if any(len(s) != 2 for s in shapes_.values()):
        raise ValueError("All model inputs must be 2-D raster arrays.")
    if len(set(shapes_.values())) != 1:
        raise ValueError(f"All rasters must share one grid; received shapes: {shapes_}")
    if not shapes_:
        raise ValueError("At least one raster input is required.")
    return next(iter(shapes_.values()))


def classify(
    backscatter_db: np.ndarray,
    cti_raw: np.ndarray,
    *,
    forest: np.ndarray | None = None,
    jrc_occurrence: np.ndarray | None = None,
    worldcover_water: np.ndarray | None = None,
    valid: np.ndarray | None = None,
    config: FloodConfig = FloodConfig(),
) -> dict[str, np.ndarray]:
    """Return fixed/adaptive binary masks and supporting diagnostic masks.

    CTI is converted using the source script's 1e-8 scale. High TWI raises
    the dB cutoff (e.g. -12.2 to -11.4), making the low-backscatter test
    more permissive. NaN/inf inputs are always excluded.
    """
    arrays: dict[str, Any] = {"backscatter_db": backscatter_db, "cti_raw": cti_raw}
    for name, arr in (("forest", forest), ("jrc_occurrence", jrc_occurrence),
                      ("worldcover_water", worldcover_water), ("valid", valid)):
        if arr is not None:
            arrays[name] = arr
    _validate_same_shape(**arrays)

    radar = np.asarray(backscatter_db, dtype=np.float32)
    twi = np.asarray(cti_raw, dtype=np.float64) * config.cti_scale
    finite = np.isfinite(radar) & np.isfinite(twi)
    if valid is not None:
        finite &= np.asarray(valid, dtype=bool)

    excluded = np.zeros(radar.shape, dtype=bool)
    if config.exclude_forest and forest is not None:
        excluded |= np.asarray(forest, dtype=bool)
    if config.exclude_jrc_permanent_water and jrc_occurrence is not None:
        excluded |= np.asarray(jrc_occurrence) >= 100
    eligible = finite & ~excluded
    high_twi = finite & (twi >= config.twi_threshold)

    fixed = eligible & (radar < config.backscatter_threshold_db)
    adaptive_threshold = np.where(
        high_twi,
        config.backscatter_threshold_db + config.high_twi_adjustment_db,
        config.backscatter_threshold_db,
    )
    adaptive = eligible & (radar < adaptive_threshold)

    if config.add_worldcover_water_bodies and worldcover_water is not None:
        # Mirrors the optional GEE add-back; disabled by default.
        wc_water = np.asarray(worldcover_water, dtype=bool) & finite
        fixed |= wc_water
        adaptive |= wc_water

    return {
        "fixed": fixed,
        "adaptive": adaptive,
        "twi": twi.astype(np.float32),
        "high_twi": high_twi,
        "eligible": eligible,
        "adaptive_threshold_db": adaptive_threshold.astype(np.float32),
    }


def clean_mask(mask: np.ndarray, radius_pixels: int = 2) -> np.ndarray:
    """Apply GEE focal_min then focal_max (square-neighbourhood opening)."""
    if radius_pixels < 0:
        raise ValueError("morphology radius cannot be negative")
    binary = np.asarray(mask, dtype=bool)
    if radius_pixels == 0:
        return binary.copy()
    size = 2 * radius_pixels + 1
    structure = np.ones((size, size), dtype=bool)
    eroded = ndimage.binary_erosion(binary, structure=structure, border_value=0)
    return ndimage.binary_dilation(eroded, structure=structure, border_value=0)


def polygonize(
    mask: np.ndarray,
    *,
    transform: Any,
    min_area_m2: float = 500.0,
    connectivity: int = 4,
    properties: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Polygonize a projected raster mask and filter by true geometry area."""
    if min_area_m2 < 0:
        raise ValueError("minimum area cannot be negative")
    if connectivity not in (4, 8):
        raise ValueError("connectivity must be 4 or 8")
    binary = np.asarray(mask, dtype=bool)
    output: list[dict[str, Any]] = []
    for geom_json, value in shapes(binary.astype("uint8"), mask=binary, transform=transform,
                                   connectivity=connectivity):
        if value != 1:
            continue
        geom = shape(geom_json)
        area = float(geom.area)
        if area >= min_area_m2:
            output.append({"geometry": geom, "area_m2": area, **(properties or {})})
    return output


def run_model(
    backscatter_db: np.ndarray,
    cti_raw: np.ndarray,
    *,
    transform: Any,
    forest: np.ndarray | None = None,
    jrc_occurrence: np.ndarray | None = None,
    worldcover_water: np.ndarray | None = None,
    valid: np.ndarray | None = None,
    config: FloodConfig = FloodConfig(),
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run both model variants and return cleaned masks, polygons and stats."""
    classified = classify(backscatter_db, cti_raw, forest=forest,
                          jrc_occurrence=jrc_occurrence,
                          worldcover_water=worldcover_water, valid=valid,
                          config=config)
    fixed_mask = clean_mask(classified["fixed"], config.morphology_radius_pixels)
    adaptive_mask = clean_mask(classified["adaptive"], config.morphology_radius_pixels)
    base_props = metadata or {}
    fixed_features = polygonize(fixed_mask, transform=transform,
                                min_area_m2=config.min_area_m2,
                                properties={**base_props, "model": "fixed_threshold"})
    adaptive_features = polygonize(adaptive_mask, transform=transform,
                                   min_area_m2=config.min_area_m2,
                                   properties={**base_props, "model": "twi_adaptive"})
    fixed_area = sum(x["area_m2"] for x in fixed_features)
    adaptive_area = sum(x["area_m2"] for x in adaptive_features)
    return {
        **classified,
        "fixed_clean": fixed_mask,
        "adaptive_clean": adaptive_mask,
        "fixed_features": fixed_features,
        "adaptive_features": adaptive_features,
        "statistics": {
            "fixed_polygon_count": len(fixed_features),
            "adaptive_polygon_count": len(adaptive_features),
            "fixed_area_m2": fixed_area,
            "adaptive_area_m2": adaptive_area,
            "area_difference_m2": adaptive_area - fixed_area,
            "additional_adaptive_pixels": int(np.count_nonzero(adaptive_mask & ~fixed_mask)),
        },
    }
