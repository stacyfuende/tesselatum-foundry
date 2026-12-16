from __future__ import annotations

import hmac
import math
import os
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import geopandas as gpd
import httpx
import numpy as np
import rasterio
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pystac_client import Client
from rasterio.enums import Resampling
from rasterio.features import rasterize, shapes
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import unary_union

SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
BRIDGE_URL = f"{SUPABASE_URL}/functions/v1/water-worker-bridge"
STAC_URL = "https://earth-search.aws.element84.com/v1"
BUCKET = "tessellatum-private"
MAX_ITEMS = 80
TILE = 1024
NDWI_THRESHOLD = 0.20
MIN_FEATURE_AREA_M2 = 100.0
WORKER_SHARED_SECRET = os.getenv("WORKER_SHARED_SECRET", "")

app = FastAPI(title="Tessellatum Surface Water Worker", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://ecosystem.vercel.app",
        "https://ecosystem-git-estate-rebuild-tessellatum-systems.vercel.app",
    ],
    allow_methods=["POST", "OPTIONS"],
    allow_headers=["content-type"],
)


def require_worker_secret(authorization: str | None) -> None:
    """Fail closed unless the caller presents the configured service bearer secret."""
    if not WORKER_SHARED_SECRET:
        raise HTTPException(status_code=503, detail="Worker authentication is not configured.")
    if not authorization:
        raise HTTPException(
            status_code=401,
            detail="A worker bearer token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    scheme, separator, supplied = authorization.partition(" ")
    if (
        not separator
        or scheme.lower() != "bearer"
        or not supplied
        or not hmac.compare_digest(supplied, WORKER_SHARED_SECRET)
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid worker credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def bridge(action: str, order_id: str, **payload: Any) -> dict[str, Any]:
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise RuntimeError("Worker is not connected to Supabase.")
    headers = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {WORKER_SHARED_SECRET}", "Content-Type": "application/json"}
    body = {"action": action, "order_id": order_id, **payload}
    with httpx.Client(timeout=45) as client:
        response = client.post(BRIDGE_URL, headers=headers, json=body)
        try:
            data = response.json()
        except Exception:
            data = {}
        if not response.is_success:
            raise RuntimeError(data.get("error") or data.get("message") or f"Bridge request failed ({response.status_code})")
        return data


def upload_signed(path: str, token: str, local_path: Path, mime: str) -> None:
    encoded_path = quote(path, safe="/")
    url = f"{SUPABASE_URL}/storage/v1/object/upload/sign/{BUCKET}/{encoded_path}?token={quote(token, safe='')}"
    headers = {"apikey": SUPABASE_KEY, "Content-Type": mime, "x-upsert": "false"}
    with httpx.Client(timeout=180) as client, local_path.open("rb") as stream:
        response = client.put(url, headers=headers, content=stream)
        response.raise_for_status()


def target_grid(bbox: list[float], area_km2: float) -> tuple[str, rasterio.Affine, int, int, float]:
    west, south, east, north = bbox
    zone = max(1, min(60, int(((((west + east) / 2) + 180) % 360) / 6) + 1))
    lat = (south + north) / 2
    crosses_zone = int((west + 180) / 6) != int((east + 180) / 6)
    epsg = 6933 if crosses_zone or area_km2 > 20000 or abs(lat) > 70 else (32600 + zone if lat >= 0 else 32700 + zone)
    crs = f"EPSG:{epsg}"
    transformer = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    xs, ys = transformer.transform([west, east, east, west], [south, south, north, north])
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    resolution = max(10.0, math.sqrt(max(area_km2, 0.01) * 1_000_000 / 12_000_000))
    width = max(1, math.ceil((maxx - minx) / resolution))
    height = max(1, math.ceil((maxy - miny) / resolution))
    return crs, from_origin(minx, maxy, resolution, resolution), width, height, resolution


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
    selected: dict[str, Any] = {}
    for item in sorted(items, key=lambda x: x.datetime or datetime.min.replace(tzinfo=timezone.utc), reverse=True):
        tile_id = str(item.properties.get("s2:mgrs_tile") or item.id.split("_")[0])
        if tile_id not in selected:
            selected[tile_id] = item
    return list(selected.values())


def detect(item: Any, grid: tuple[str, rasterio.Affine, int, int, float]) -> list[dict[str, Any]]:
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
                    for geom_json, _ in shapes(water.astype("uint8"), mask=water, transform=win_transform, connectivity=8):
                        geom = shape(geom_json)
                        if geom.area < max(MIN_FEATURE_AREA_M2, resolution * resolution * 2):
                            continue
                        component_mask = rasterize([(geom_json, 1)], out_shape=water.shape, transform=win_transform, fill=0, dtype="uint8").astype(bool)
                        component_values = ndwi[component_mask & water]
                        results.append({
                            "geometry": geom,
                            "ndwi_mean": float(component_values.mean()) if component_values.size else float("nan"),
                            "obs_date": item.datetime.date().isoformat() if item.datetime else None,
                            "scene_id": item.id,
                            "cloud_pct": float(item.properties.get("eo:cloud_cover", 100)),
                        })
    return results


def write_output(features: list[dict[str, Any]], output_format: str, grid: tuple[str, rasterio.Affine, int, int, float], workdir: Path) -> tuple[Path, str, int]:
    crs, _, _, _, resolution = grid
    merged = unary_union([f["geometry"] for f in features]) if features else None
    geoms = list(merged.geoms) if merged is not None and hasattr(merged, "geoms") else ([merged] if merged is not None else [])
    records = []
    for i, geom in enumerate(geoms, 1):
        if geom.is_empty or geom.area < max(MIN_FEATURE_AREA_M2, resolution * resolution * 2):
            continue
        touching = [f for f in features if f["geometry"].intersects(geom)]
        records.append({
            "candidate_id": f"SW-{i:06d}",
            "area_m2": round(float(geom.area), 2),
            "ndwi_mean": round(float(np.mean([f["ndwi_mean"] for f in touching])), 4),
            "obs_date": max((f["obs_date"] or "" for f in touching), default="") or None,
            "source": "Sentinel-2 L2A",
            "ndwi_min": NDWI_THRESHOLD,
            "pixel_m": round(resolution, 2),
            "geometry": geom,
        })
    if records:
        gdf = gpd.GeoDataFrame(records, geometry="geometry", crs=crs).to_crs("EPSG:4326")
    else:
        gdf = gpd.GeoDataFrame({
            "candidate_id": [], "area_m2": [], "ndwi_mean": [], "obs_date": [],
            "source": [], "ndwi_min": [], "pixel_m": []
        }, geometry=gpd.GeoSeries([], crs=crs), crs=crs).to_crs("EPSG:4326")
    if output_format == "geojson":
        path = workdir / "surface_water_candidates.geojson"
        gdf.to_file(path, driver="GeoJSON", engine="pyogrio")
        mime = "application/geo+json"
    elif output_format == "shapefile":
        folder = workdir / "shapefile"
        folder.mkdir()
        gdf.to_file(folder / "surface_water_candidates.shp", driver="ESRI Shapefile", engine="pyogrio")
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


def run_order(order_id: str) -> None:
    token = None
    try:
        claim = bridge("claim", order_id)
        token = claim["completion_token"]
        bbox_obj = claim["request"]["bbox"]
        bbox = [float(bbox_obj[k]) for k in ("west", "south", "east", "north")]
        area = float(claim["request"]["area_km2"])
        output_format = claim["request"]["output_format"]
        grid = target_grid(bbox, area)
        items = scene_items(bbox)
        features: list[dict[str, Any]] = []
        for item in items:
            features.extend(detect(item, grid))
        with tempfile.TemporaryDirectory(prefix="water-order-") as temp:
            path, mime, count = write_output(features, output_format, grid, Path(temp))
            upload_signed(claim["upload_path"], claim["upload_token"], path, mime)
            manifest = {
                "bucket": BUCKET,
                "path": claim["upload_path"],
                "filename": path.name,
                "feature_count": count,
                "format": output_format,
                "crs": "EPSG:4326",
                "processing_crs": grid[0],
                "pixel_size_m": grid[4],
                "ndwi_threshold": NDWI_THRESHOLD,
                "minimum_feature_area_m2": max(MIN_FEATURE_AREA_M2, grid[4] ** 2 * 2),
                "source": "Element 84 Earth Search / Sentinel-2 L2A",
                "scenes": [{"id": x.id, "date": x.datetime.isoformat() if x.datetime else None,
                            "cloud_pct": x.properties.get("eo:cloud_cover")} for x in items],
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "review_required": True,
            }
            bridge("complete", order_id, completion_token=token, manifest=manifest)
    except Exception as exc:
        if token:
            try:
                bridge("fail", order_id, completion_token=token, error=str(exc)[:500])
            except Exception:
                pass
        print(f"surface-water job failed for {order_id}: {exc}", flush=True)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "surface-water-worker", "version": "0.2.0"}


@app.post("/jobs/{order_id}/run", status_code=202)
def process_job(
    order_id: str,
    background_tasks: BackgroundTasks,
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    require_worker_secret(authorization)
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise HTTPException(status_code=503, detail="Worker is not configured.")
    background_tasks.add_task(run_order, order_id)
    return {"accepted": "true", "order_id": order_id, "status": "queued"}


@app.post("/preview")
def preview_dataset(payload: dict[str, Any]) -> dict[str, Any]:
    signed_url = str(payload.get("signed_url") or "")
    parsed = urlparse(signed_url)
    expected_host = urlparse(SUPABASE_URL).netloc if SUPABASE_URL else ""
    if parsed.scheme != "https" or parsed.netloc != expected_host or not parsed.path.startswith("/storage/v1/object/sign/" + BUCKET + "/"):
        raise HTTPException(status_code=400, detail="A valid private Tessellatum dataset link is required.")
    try:
        with httpx.Client(timeout=90, follow_redirects=True) as client:
            response = client.get(signed_url)
            response.raise_for_status()
            if len(response.content) > 100 * 1024 * 1024:
                raise HTTPException(status_code=413, detail="Dataset is too large for map preview.")
        with tempfile.TemporaryDirectory(prefix="water-preview-") as temp:
            source = Path(temp) / "dataset.gpkg"
            source.write_bytes(response.content)
            gdf = gpd.read_file(source)
            if gdf.crs is not None and str(gdf.crs).upper() != "EPSG:4326":
                gdf = gdf.to_crs("EPSG:4326")
            return {"type": "FeatureCollection", "features": __import__("json").loads(gdf.to_json())["features"]}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Could not read spatial dataset: {str(exc)[:240]}") from exc
