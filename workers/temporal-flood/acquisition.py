"""STAC discovery and raster acquisition for Sentinel-1 RTC and Copernicus DEM."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import from_bounds

PC_STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
DEM_STAC = PC_STAC


@dataclass(frozen=True)
class Scene:
    item_id: str
    acquired: datetime
    orbit_state: str | None
    relative_orbit: int | None
    asset_href: str
    asset_key: str


def _collection(catalog: Client, preferred: str) -> str:
    """Resolve collection ID by exact ID or descriptive title."""
    collections = list(catalog.get_collections())
    exact = [c.id for c in collections if c.id == preferred]
    if exact:
        return exact[0]
    matches = [c.id for c in collections
               if preferred.replace("-", " ").lower() in
               (c.title or "").replace("-", " ").lower()]
    if len(matches) == 1:
        return matches[0]
    raise RuntimeError(f"Could not uniquely resolve STAC collection {preferred!r}; found {[c.id for c in collections]}")


def search_sentinel1_rtc(
    bbox: list[float],
    start: str,
    end_exclusive: str,
    *,
    polarization: str = "vh",
    orbit_state: str | None = "ascending",
    relative_orbit: int | None = None,
    max_items: int = 200,
    catalog_url: str = PC_STAC,
) -> list[Scene]:
    """Find RTC acquisitions; returns signed COG asset references.

    Dates use STAC's inclusive-start/exclusive-end interval convention.
    Orbit filtering is explicit to avoid mixing geometries by default.
    """
    if len(bbox) != 4 or not (bbox[0] < bbox[2] and bbox[1] < bbox[3]):
        raise ValueError("bbox must be [west, south, east, north]")
    if datetime.fromisoformat(end_exclusive) <= datetime.fromisoformat(start):
        raise ValueError("end must be later than start")
    pol = polarization.lower()
    if pol not in {"vv", "vh"}:
        raise ValueError("polarization must be 'vv' or 'vh'")

    catalog = Client.open(catalog_url)
    collection_id = _collection(catalog, "sentinel-1-rtc")
    query: dict[str, Any] = {}
    if orbit_state:
        query["sat:orbit_state"] = {"eq": orbit_state.lower()}
    if relative_orbit is not None:
        query["sat:relative_orbit"] = {"eq": int(relative_orbit)}
    search = catalog.search(
        collections=[collection_id],
        bbox=bbox,
        datetime=f"{start}/{end_exclusive}",
        query=query or None,
        max_items=max_items,
    )
    scenes: list[Scene] = []
    for item in search.items():
        key = next((k for k in (pol, pol.upper()) if k in item.assets), None)
        if key is None:
            continue
        dt = item.datetime
        if dt is None:
            continue
        props = item.properties
        href = planetary_computer.sign(item.assets[key].href)
        scenes.append(Scene(
            item_id=item.id,
            acquired=dt,
            orbit_state=props.get("sat:orbit_state"),
            relative_orbit=props.get("sat:relative_orbit"),
            asset_href=href,
            asset_key=key,
        ))
    scenes.sort(key=lambda s: s.acquired)
    if not scenes:
        raise RuntimeError("No matching Sentinel-1 RTC scenes found for this AOI and date range.")
    return scenes


def linear_power_to_db(values: np.ndarray) -> np.ma.MaskedArray:
    """Convert linear radar power to dB; non-positive and invalid cells become masked."""
    arr = np.ma.masked_invalid(np.ma.asarray(values, dtype=np.float32))
    arr = np.ma.masked_where(arr <= 0, arr)
    with np.errstate(divide="ignore", invalid="ignore"):
        return 10.0 * np.ma.log10(arr)


def read_asset_on_grid(
    href: str,
    *,
    crs: str,
    transform: Any,
    width: int,
    height: int,
    resampling: Resampling = Resampling.bilinear,
) -> np.ma.MaskedArray:
    """Read a signed COG onto the requested analysis grid."""
    with rasterio.open(href) as src:
        with WarpedVRT(src, crs=crs, transform=transform, width=width,
                       height=height, resampling=resampling) as vrt:
            data = vrt.read(1, masked=True, out_dtype="float32")
            scale = src.scales[0] if src.scales else 1.0
            offset = src.offsets[0] if src.offsets else 0.0
            data = data * scale + offset
            # Planetary Computer Sentinel-1 RTC vv/vh assets are linear
            # backscatter power, whereas the flood classifier uses dB.
            return linear_power_to_db(data)


def temporal_composite(
    scenes: list[Scene],
    *,
    crs: str,
    transform: Any,
    width: int,
    height: int,
    mode: str = "median",
) -> tuple[np.ndarray, np.ndarray]:
    """Composite RTC scenes in dB space, returning data and valid-observation count."""
    if mode not in {"median", "latest"}:
        raise ValueError("mode must be 'median' or 'latest'")
    selected = scenes[-1:] if mode == "latest" else scenes
    stack = []
    for scene in selected:
        arr = read_asset_on_grid(scene.asset_href, crs=crs, transform=transform,
                                 width=width, height=height)
        stack.append(np.asarray(arr.filled(np.nan), dtype=np.float32))
    cube = np.stack(stack)
    count = np.isfinite(cube).sum(axis=0).astype(np.uint16)
    with np.errstate(all="ignore"):
        composite = np.nanmedian(cube, axis=0) if mode == "median" else cube[-1]
    composite[count == 0] = np.nan
    return composite.astype(np.float32), count


def search_copernicus_dem(
    bbox: list[float],
    *,
    catalog_url: str = DEM_STAC,
) -> list[dict[str, str]]:
    """Discover public Copernicus DEM GLO-30 COG assets intersecting bbox.

    The DEM is a static collection in Microsoft's Planetary Computer STAC.
    The previous S3 bucket root was not a STAC API endpoint and returned an
    empty/non-JSON response to pystac-client.
    """
    catalog = Client.open(catalog_url)
    collection_id = "cop-dem-glo-30"
    try:
        collection = catalog.get_collection(collection_id)
    except Exception as exc:
        raise RuntimeError(
            f"Could not open Copernicus DEM collection {collection_id!r} "
            f"at {catalog_url}: {exc}"
        ) from exc

    items = list(catalog.search(
        collections=[collection.id],
        bbox=bbox,
        max_items=100,
    ).items())
    results = []
    for item in items:
        for key, asset in item.assets.items():
            media = (asset.media_type or "").lower()
            if key.lower() == "data" or "geotiff" in media or "tiff" in media:
                href = planetary_computer.sign(asset.href)
                results.append({
                    "item_id": item.id,
                    "asset_key": key,
                    "href": href,
                })
                break
    if not results:
        raise RuntimeError(
            "No Copernicus DEM GLO-30 tiles found for this AOI from "
            f"{catalog_url}."
        )
    return results
