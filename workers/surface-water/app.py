from __future__ import annotations

import io
import json
import math
import os
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import httpx
import numpy as np
import rasterio
from fastapi import FastAPI, Header, HTTPException
from rasterio.features import shapes
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.enums import Resampling
from rasterio.windows import Window
from pystac_client import Client
from shapely.geometry import box, shape
from shapely.ops import unary_union, transform as geom_transform
from pyproj import Transformer

app = FastAPI(title="Tessellatum Surface Water Worker", version="0.1.0")
STAC_URL = "https://earth-search.aws.element84.com/v1"
BUCKET = "tessellatum-private"
MAX_ITEMS = 80
TILE = 1024
NDWI_THRESHOLD = 0.20
MIN_FEATURE_AREA_M2 = 100.0


def env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing service configuration: {name}")
    return value


def supabase_headers() -> dict[str, str]:
    key = env("SUPABASE_SERVICE_ROLE_KEY")
    return {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def rest_get(path: str, params: dict[str, str] | None = None) -> Any:
    with httpx.Client(timeout=45) as client:
        response = client.get(env("SUPABASE_URL") + path, headers=supabase_headers(), params=params)
        response.raise_for_status()
        return response.json()


def rest_patch(path: str, payload: dict[str, Any], params: dict[str, str]) -> Any:
    headers = {**supabase_headers(), "Prefer": "return=representation"}
    with httpx.Client(timeout=45) as client:
        response = client.patch(env("SUPABASE_URL") + path, headers=headers, params=params, json=payload)
        response.raise_for_status()
        return response.json()


def upload_file(local_path: Path, object_path: str, mime: str) -> None:
    key = env("SUPABASE_SERVICE_ROLE_KEY")
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": mime, "x-upsert": "false"}
    with httpx.Client(timeout=180) as client, local_path.open("rb") as stream:
        response = client.post(f"{env('SUPABASE_URL')}/storage/v1/object/{BUCKET}/{object_path}", headers=headers, content=stream)
        response.raise_for_status()


def target_grid(bbox: list[float], area_km2: float) -> tuple[str, rasterio.Affine, int, int, float]:
    west, south, east, north = bbox
    zone = int(((((west + east) / 2) + 180) % 360) / 6) + 1
    lat = (south + north) / 2
    crosses_zone = int((west + 180) / 6) != int((east + 180) / 6)
    epsg = 6933 if crosses_zone or area_km2 > 20000 or abs(lat) > 70 else (32600 + zone if lat >= 0 else 32700 + zone)
    crs = f"EPSG:{epsg}"
    transformer = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    xs, ys = transformer.transform([west, east, east, west], [south, south, north, north])
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    # Keep the raster bounded for the free-tier worker; large areas use coarser cells.
    resolution = max(10.0, math.sqrt(max(area_km2, 0.01) * 1_000_000 / 12_000_000))
    width = max(1, math.ceil((maxx - minx) / resolution))
    height = max(1, math.ceil((maxy - miny) / resolution))
    transform = from_origin(minx, maxy, resolution, resolution)
    return crs, transform, width, height, resolution


def scene_items(bbox: list[float]) -> list[Any]:
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=120)).date().isoformat()
    end = now.date().isoformat()
    catalog = Client.open(STAC_URL)
    search = catalog.search(
        collections=["sentinel-2-l2a"],
        bbox=bbox,
        datetime=f"{start}/{end}",
        query={"eo:cloud_cover": {"lt": 55}},
        max_items=MAX_ITEMS,
    )
    items = list(search.items())
    if not items:
        raise RuntimeError("No suitable Sentinel-2 observations found for this area in the last 120 days.")
    # Latest qualifying observation per MGRS tile; avoids duplicate overlapping acquisitions.
    selected: dict[str, Any] = {}
    for item in sorted(items, key=lambda x: x.datetime or datetime.min.replace(tzinfo=timezone.utc), reverse=True):
        tile_id = str(item.properties.get("s2:mgrs_tile") or item.id.split("_")[0])
        if tile_id not in selected:
            selected[tile_id] = item
    return list(selected.values())


def detect(item: Any, bbox: list[float], grid: tuple[str, rasterio.Affine, int, int, float]) -> list[dict[str, Any]]:
    crs, transform, width, height, resolution = grid
    assets = item.assets
    for required in ("green", "nir", "scl"):
        if required not in assets:
            raise RuntimeError(f"Sentinel-2 asset missing: {required}")
    results: list[dict[str, Any]] = []
    with rasterio.open(assets["green"].href) as green_src, \
         rasterio.open(assets["nir"].href) as nir_src, \
         rasterio.open(assets["scl"].href) as scl_src:
        common = dict(crs=crs, transform=transform, width=width, height=height)
        with WarpedVRT(green_src, resampling=Resampling.bilinear, **common) as green_vrt, \
             WarpedVRT(nir_src, resampling=Resampling.bilinear, **common) as nir_vrt, \
             WarpedVRT(scl_src, resampling=Resampling.nearest, **common) as scl_vrt:
            for row in range(0, height, TILE):
                for col in range(0, width, TILE):
                    win = Window(col, row, min(TILE, width-col), min(TILE, height-row))
                    g = green_vrt.read(1, window=win, out_dtype="float32")
                    n = nir_vrt.read(1, window=win, out_dtype="float32")
                    scl = scl_vrt.read(1, window=win)
                    valid = (g > 0) & (n >= 0) & np.isin(scl, [4, 5, 6])
                    denom = g + n
                    ndwi = np.zeros(g.shape, dtype="float32")
                    np.divide(g - n, denom, out=ndwi, where=valid & (denom != 0))
                    water = valid & (ndwi >= NDWI_THRESHOLD)
                    if not water.any():
                        continue
                    win_transform = rasterio.windows.transform(win, transform)
                    for geom_json, value in shapes(water.astype("uint8"), mask=water, transform=win_transform, connectivity=8):
                        geom = shape(geom_json)
                        if geom.area < max(MIN_FEATURE_AREA_M2, resolution * resolution * 2):
                            continue
                        results.append({
                            "geometry": geom,
                            "ndwi_mean": float(np.nanmean(ndwi[water])),
                            "obs_date": item.datetime.date().isoformat() if item.datetime else None,
                            "scene_id": item.id,
                            "cloud_pct": float(item.properties.get("eo:cloud_cover", 100)),
                            "pixel_m": round(resolution, 2),
                        })
    return results


def write_output(features: list[dict[str, Any]], order: dict[str, Any], grid: tuple[str, rasterio.Affine, int, int, float], workdir: Path) -> tuple[Path, str, int]:
    crs, _, _, _, resolution = grid
    if not features:
        raise RuntimeError("No candidate water features passed the detection and minimum-area filters.")
    # Union overlapping candidate fragments from adjacent scene tiles, then rebuild attributes.
    merged = unary_union([f["geometry"] for f in features])
    geoms = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
    records = []
    for i, geom in enumerate(geoms, 1):
        if geom.is_empty or geom.area < max(MIN_FEATURE_AREA_M2, resolution * resolution * 2):
            continue
        records.append({
            "candidate_id": f"SW-{i:06d}",
            "area_m2": round(float(geom.area), 2),
            "ndwi_mean": round(float(np.mean([f["ndwi_mean"] for f in features if f["geometry"].intersects(geom)])), 4),
            "obs_date": max((f["obs_date"] or "" for f in features if f["geometry"].intersects(geom)), default="") or None,
            "source": "Sentinel-2 L2A",
            "ndwi_min": NDWI_THRESHOLD,
            "pixel_m": round(resolution, 2),
            "geometry": geom,
        })
    if not records:
        raise RuntimeError("No mapped features remained after geometry validation.")
    gdf = gpd.GeoDataFrame(records, geometry="geometry", crs=crs).to_crs("EPSG:4326")
    fmt = (order.get("request") or {}).get("output_format", "gpkg")
    if fmt == "geojson":
        path = workdir / "surface_water_candidates.geojson"
        gdf.to_file(path, driver="GeoJSON", engine="pyogrio")
        mime = "application/geo+json"
    elif fmt == "shapefile":
        folder = workdir / "shapefile"
        folder.mkdir()
        shp = folder / "surface_water_candidates.shp"
        gdf.to_file(shp, driver="ESRI Shapefile", engine="pyogrio")
        path = workdir / "surface_water_candidates.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for child in folder.iterdir():
                archive.write(child, child.name)
        mime = "application/zip"
    else:
        path = workdir / "surface_water_candidates.gpkg"
        gdf.to_file(path, layer="water_candidates", driver="GPKG", engine="pyogrio")
        mime = "application/geopackage+sqlite3"
    return path, mime, len(gdf)


def run_order(order_id: str) -> dict[str, Any]:
    params = {"id": f"eq.{order_id}", "product_slug": "eq.surface-water-mapping", "select": "*"}
    orders = rest_get("/rest/v1/commerce_orders", params)
    if not orders:
        raise RuntimeError("Order not found.")
    order = orders[0]
    if order.get("status") == "quality_check":
        return {"order_id": order_id, "status": "quality_check", "manifest": order.get("delivery_manifest")}
    if order.get("status") not in ("paid", "processing"):
        raise RuntimeError("Only verified paid orders can be processed.")
    jobs = rest_get("/rest/v1/commerce_fulfilment_jobs", {
        "order_id": f"eq.{order_id}", "job_type": "eq.water_location_dataset", "select": "*", "order": "created_at.desc", "limit": "1"
    })
    if not jobs:
        raise RuntimeError("No fulfilment job exists for this order.")
    job = jobs[0]
    if job.get("status") in ("running", "quality_check", "delivered"):
        raise RuntimeError(f"Fulfilment job is already {job.get('status')}.")
    claimed = rest_patch("/rest/v1/commerce_fulfilment_jobs", {
        "status": "running", "started_at": datetime.now(timezone.utc).isoformat()
    }, {"id": f"eq.{job['id']}", "status": f"eq.{job.get('status')}"})
    if not claimed:
        raise RuntimeError("Another worker has already claimed this order.")
    rest_patch("/rest/v1/commerce_orders", {"status": "processing"}, {"id": f"eq.{order_id}"})
    try:
        req = order.get("request") or {}
        bbox_obj = req.get("bbox") or {}
        bbox = [float(bbox_obj[k]) for k in ("west", "south", "east", "north")]
        area = float((order.get("quote_snapshot") or {}).get("area_km2") or req.get("area_km2") or 0)
        grid = target_grid(bbox, area)
        items = scene_items(bbox)
        features: list[dict[str, Any]] = []
        for item in items:
            features.extend(detect(item, bbox, grid))
        with tempfile.TemporaryDirectory(prefix="water-order-") as temp:
            workdir = Path(temp)
            path, mime, count = write_output(features, order, grid, workdir)
            object_path = f"water-orders/{order_id}/{path.name}"
            upload_file(path, object_path, mime)
        manifest = {
            "bucket": BUCKET, "path": object_path, "filename": path.name,
            "feature_count": count, "format": req.get("output_format", "gpkg"),
            "crs": "EPSG:4326", "processing_crs": grid[0], "pixel_size_m": grid[4],
            "ndwi_threshold": NDWI_THRESHOLD, "minimum_feature_area_m2": max(MIN_FEATURE_AREA_M2, grid[4]**2*2),
            "source": "Element 84 Earth Search / Sentinel-2 L2A",
            "scenes": [{"id": x.id, "date": x.datetime.isoformat() if x.datetime else None,
                        "cloud_pct": x.properties.get("eo:cloud_cover")} for x in items],
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "review_required": True,
        }
        rest_patch("/rest/v1/commerce_fulfilment_jobs", {
            "status": "quality_check", "completed_at": datetime.now(timezone.utc).isoformat(),
            "output_manifest": manifest
        }, {"id": f"eq.{job['id']}"})
        rest_patch("/rest/v1/commerce_orders", {
            "status": "quality_check", "delivery_manifest": manifest
        }, {"id": f"eq.{order_id}"})
        return {"order_id": order_id, "status": "quality_check", "feature_count": count, "manifest": manifest}
    except Exception as exc:
        rest_patch("/rest/v1/commerce_fulfilment_jobs", {"status": "failed", "output_manifest": {"error": str(exc)[:500]}}, {"id": f"eq.{job['id']}"})
        rest_patch("/rest/v1/commerce_orders", {"status": "processing", "delivery_notes": str(exc)[:500]}, {"id": f"eq.{order_id}"})
        raise


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "surface-water-worker", "version": "0.1.0"}


@app.post("/jobs/{order_id}/run")
def process_job(order_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    secret = os.getenv("WORKER_SHARED_SECRET", "")
    if not secret or authorization != f"Bearer {secret}":
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        return run_order(order_id)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)[:500])
