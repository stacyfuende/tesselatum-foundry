"""Evidence-led route-network analysis for Foundry.

The workflow deliberately reports geometry and stop observations separately from
service claims. It does not infer headways, passenger demand, transfer service,
legal authority, or operational frequency from route geometry alone.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pyproj import CRS, Geod, Transformer
from shapely.geometry import LineString, MultiLineString, Point, shape
from shapely.ops import transform


GEOD = Geod(ellps="WGS84")
NEAR_ROUTE_TOLERANCE_M = 25.0
STOP_ON_ROUTE_TOLERANCE_M = 30.0
TRANSFER_CANDIDATE_TOLERANCE_M = 50.0
SAMPLE_SPACING_M = 20.0
MAX_SAMPLES_PER_PAIR = 500
MAX_ROUTES_PER_RUN = 100
MAX_STOPS_PER_RUN = 2000


def _finite_number(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return number


def _normalise_routes(document: Any) -> list[dict[str, Any]]:
    if isinstance(document, dict) and isinstance(document.get("routes"), list):
        raw_routes = document["routes"]
    elif isinstance(document, dict) and document.get("type") == "FeatureCollection":
        raw_routes = []
        for index, feature in enumerate(document.get("features") or []):
            properties = feature.get("properties") or {}
            raw_routes.append({
                "id": feature.get("id") or properties.get("route_id") or f"route-{index + 1}",
                "name": properties.get("route_name") or properties.get("name") or f"Route {index + 1}",
                "line": feature.get("geometry"),
                "stops": properties.get("stops") or feature.get("stops") or [],
            })
    else:
        raise ValueError("Input must be a RouteTool {routes:[...]} document or a GeoJSON FeatureCollection")

    if not raw_routes:
        raise ValueError("The input contains no routes")
    if len(raw_routes) > MAX_ROUTES_PER_RUN:
        raise ValueError(f"A maximum of {MAX_ROUTES_PER_RUN} routes is supported per run")

    routes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_routes):
        if not isinstance(raw, dict):
            raise ValueError(f"Route {index + 1} must be an object")
        route_id = str(raw.get("id") or raw.get("route_id") or f"route-{index + 1}").strip()
        if not route_id or route_id in seen_ids:
            raise ValueError(f"Route identifiers must be present and unique (duplicate: {route_id!r})")
        seen_ids.add(route_id)
        name = str(raw.get("name") or raw.get("route_name") or route_id).strip()
        geometry = raw.get("line") or raw.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("type") not in {"LineString", "MultiLineString"}:
            raise ValueError(f"Route {route_id} must contain a LineString or MultiLineString geometry")
        try:
            line = shape(geometry)
        except Exception as exc:
            raise ValueError(f"Route {route_id} has an unreadable geometry: {exc}") from exc
        if line.is_empty or not line.is_valid or line.length <= 0:
            raise ValueError(f"Route {route_id} has an empty, invalid, or zero-length geometry")
        coords = list(line.coords) if isinstance(line, LineString) else [coord for part in line.geoms for coord in part.coords]
        if len(coords) < 2:
            raise ValueError(f"Route {route_id} needs at least two coordinates")
        for coordinate in coords:
            if len(coordinate) != 2:
                raise ValueError(f"Route {route_id} must use 2D coordinates")
            lon = _finite_number(coordinate[0], f"Route {route_id} longitude")
            lat = _finite_number(coordinate[1], f"Route {route_id} latitude")
            if not -180 <= lon <= 180 or not -90 <= lat <= 90:
                raise ValueError(f"Route {route_id} contains coordinates outside WGS84 longitude/latitude bounds")
        routes.append({
            "id": route_id,
            "name": name or route_id,
            "geometry": line,
            "coordinate_count": len(coords),
            "stops": raw.get("stops") if isinstance(raw.get("stops"), list) else [],
        })
    return routes


def _normalise_stops(routes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    stops: list[dict[str, Any]] = []
    for route in routes:
        for index, raw in enumerate(route["stops"]):
            if not isinstance(raw, dict):
                continue
            lat_value = raw.get("lat", raw.get("latitude"))
            lon_value = raw.get("lng", raw.get("lon", raw.get("longitude")))
            if lat_value is None or lon_value is None:
                continue
            lat = _finite_number(lat_value, f"Stop on route {route['id']} latitude")
            lon = _finite_number(lon_value, f"Stop on route {route['id']} longitude")
            if not -90 <= lat <= 90 or not -180 <= lon <= 180:
                raise ValueError(f"Stop on route {route['id']} is outside WGS84 longitude/latitude bounds")
            stops.append({
                "route_id": route["id"],
                "route_name": route["name"],
                "id": str(raw.get("id") or f"{route['id']}-stop-{index + 1}"),
                "name": str(raw.get("name") or f"Stop {index + 1}"),
                "time": str(raw.get("time") or raw.get("arrival_time") or "").strip(),
                "type": str(raw.get("type") or "").strip(),
                "point": Point(lon, lat),
            })
    if len(stops) > MAX_STOPS_PER_RUN:
        raise ValueError(f"A maximum of {MAX_STOPS_PER_RUN} coordinate-bearing stops is supported per run")
    return stops


def _metric_projection(routes: list[dict[str, Any]]) -> Transformer:
    minx = min(route["geometry"].bounds[0] for route in routes)
    miny = min(route["geometry"].bounds[1] for route in routes)
    maxx = max(route["geometry"].bounds[2] for route in routes)
    maxy = max(route["geometry"].bounds[3] for route in routes)
    if maxx - minx > 5 or maxy - miny > 5:
        raise ValueError("Route extent exceeds the supported local-analysis window (5 degrees); split the dataset into regional runs")
    lon0 = (minx + maxx) / 2
    lat0 = (miny + maxy) / 2
    local_crs = CRS.from_proj4(
        f"+proj=aeqd +lat_0={lat0:.8f} +lon_0={lon0:.8f} +datum=WGS84 +units=m +no_defs"
    )
    return Transformer.from_crs(CRS.from_epsg(4326), local_crs, always_xy=True)


def _nearby_share(shorter: Any, other: Any, tolerance_m: float) -> tuple[float, float, int]:
    length = float(shorter.length)
    if length <= 0:
        return 0.0, 0.0, 0
    sample_count = min(MAX_SAMPLES_PER_PAIR, max(2, int(math.ceil(length / SAMPLE_SPACING_M)) + 1))
    near_count = 0
    for index in range(sample_count):
        distance_along = length * index / (sample_count - 1)
        if other.distance(shorter.interpolate(distance_along)) <= tolerance_m:
            near_count += 1
    share = near_count / sample_count
    return share * 100.0, share * length, sample_count


def _round(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


def analyse_route_network(document: Any, *, run_id: str | None = None, input_sha256: str | None = None) -> dict[str, Any]:
    routes = _normalise_routes(document)
    stops = _normalise_stops(routes)
    transformer = _metric_projection(routes)

    projected: dict[str, Any] = {}
    route_rows: list[dict[str, Any]] = []
    stop_rows: list[dict[str, Any]] = []
    route_by_id = {route["id"]: route for route in routes}

    for route in routes:
        metric_line = transform(transformer.transform, route["geometry"])
        projected[route["id"]] = metric_line
        geodesic_length = abs(float(GEOD.geometry_length(route["geometry"])))
        stop_subset = [stop for stop in stops if stop["route_id"] == route["id"]]
        distances = [
            float(metric_line.distance(transform(transformer.transform, stop["point"])))
            for stop in stop_subset
        ]
        covered = sum(distance <= STOP_ON_ROUTE_TOLERANCE_M for distance in distances)
        route_rows.append({
            "route_id": route["id"],
            "name": route["name"],
            "length_m": _round(geodesic_length),
            "coordinate_count": route["coordinate_count"],
            "stop_count": len(stop_subset),
            "stops_within_30m_of_geometry": covered,
            "stops_outside_30m_of_geometry": len(stop_subset) - covered,
            "maximum_stop_offset_m": _round(max(distances), 2) if distances else None,
        })
        for stop, distance in zip(stop_subset, distances):
            stop_rows.append({
                "route_id": stop["route_id"],
                "route_name": stop["route_name"],
                "stop_id": stop["id"],
                "stop_name": stop["name"],
                "longitude": _round(stop["point"].x, 7),
                "latitude": _round(stop["point"].y, 7),
                "offset_from_route_m": _round(distance),
                "on_route_within_30m": distance <= STOP_ON_ROUTE_TOLERANCE_M,
                "time_observed": bool(stop["time"]),
                "stop_type": stop["type"] or None,
            })

    route_rows.sort(key=lambda row: (-row["length_m"], row["route_id"]))
    pairwise: list[dict[str, Any]] = []
    for left_index, left in enumerate(routes):
        for right in routes[left_index + 1:]:
            left_line = projected[left["id"]]
            right_line = projected[right["id"]]
            left_is_shorter = left_line.length <= right_line.length
            shorter = left_line if left_is_shorter else right_line
            other = right_line if left_is_shorter else left_line
            share, estimated_near_length, sample_count = _nearby_share(shorter, other, NEAR_ROUTE_TOLERANCE_M)
            exact_shared_length = float(left_line.intersection(right_line).length)
            pairwise.append({
                "route_a_id": left["id"],
                "route_a_name": left["name"],
                "route_b_id": right["id"],
                "route_b_name": right["name"],
                "minimum_separation_m": _round(left_line.distance(right_line)),
                "exact_shared_geometry_m": _round(exact_shared_length),
                "shorter_route_share_within_25m_pct": _round(share),
                "estimated_nearby_length_m": _round(estimated_near_length),
                "sample_count": sample_count,
                "measure_definition": "Share of evenly spaced samples on the shorter route within 25 m of the other route; not proof of shared road use or service overlap.",
            })
    pairwise.sort(key=lambda row: (-row["shorter_route_share_within_25m_pct"], row["minimum_separation_m"]))

    transfer_candidates: list[dict[str, Any]] = []
    projected_stops = [
        (stop, transform(transformer.transform, stop["point"]))
        for stop in stops
    ]
    for index, (left, left_point) in enumerate(projected_stops):
        for right, right_point in projected_stops[index + 1:]:
            if left["route_id"] == right["route_id"]:
                continue
            distance = float(left_point.distance(right_point))
            if distance <= TRANSFER_CANDIDATE_TOLERANCE_M:
                transfer_candidates.append({
                    "route_a_id": left["route_id"],
                    "route_a_name": left["route_name"],
                    "stop_a_id": left["id"],
                    "stop_a_name": left["name"],
                    "route_b_id": right["route_id"],
                    "route_b_name": right["route_name"],
                    "stop_b_id": right["id"],
                    "stop_b_name": right["name"],
                    "separation_m": _round(distance),
                    "interpretation": "Spatial proximity candidate only; transfer service, safe pedestrian access and interchange facilities are unverified.",
                })
    transfer_candidates.sort(key=lambda row: row["separation_m"])

    names = Counter(route["name"].casefold() for route in routes)
    duplicate_names = sorted(name for name, count in names.items() if count > 1)
    timed_stops = sum(1 for stop in stops if stop["time"])
    total_length = sum(row["length_m"] for row in route_rows)
    validation_findings = [
        {"code": "route_count", "status": "passed", "observed": len(routes), "message": "All route geometries were parsed and checked."},
        {"code": "route_geometry", "status": "passed", "observed": len(route_rows), "message": "Every route is a valid, non-empty 2D WGS84 line geometry."},
        {"code": "stop_observations", "status": "passed", "observed": len(stop_rows), "message": "All coordinate-bearing stop observations were checked against their route geometry."},
        {"code": "metric_bounds", "status": "passed", "observed": len(pairwise), "message": "All proximity measures are finite and within their declared bounds."},
    ]
    if any(not math.isfinite(row["length_m"]) or row["length_m"] <= 0 for row in route_rows):
        raise ValueError("Independent route-length validation failed")
    if any(not 0 <= row["shorter_route_share_within_25m_pct"] <= 100 for row in pairwise):
        raise ValueError("Independent corridor-share validation failed")

    return {
        "schema_version": "1.0.0",
        "run_id": run_id or f"run:{uuid.uuid4().hex}",
        "created_at": datetime.now(UTC).isoformat(),
        "workflow": "route-intelligence.network-baseline@1.0.0",
        "engine": {"name": "tessellatum-foundry", "version": "0.1.0", "execution_boundary": "vercel-sandbox"},
        "input": {
            "format": "RouteTool routes JSON or GeoJSON FeatureCollection",
            "crs": "OGC:CRS84 / WGS84 longitude-latitude",
            "sha256": input_sha256,
            "route_count": len(routes),
            "stop_observation_count": len(stop_rows),
        },
        "method": {
            "route_length": "Ellipsoidal geodesic length on WGS84 (pyproj.Geod).",
            "metric_analysis_crs": "Local azimuthal equidistant projection centred on the route extent.",
            "nearby_corridor": "Evenly spaced samples on the shorter route, tested against a 25 m distance threshold.",
            "stop_alignment": "Stop point distance to its declared route geometry; 30 m screening threshold.",
            "transfer_candidates": "Cross-route stop pairs within 50 m straight-line distance.",
            "limitations": [
                "Geometry proximity does not establish shared road use, legal route authority, or operational service overlap.",
                "Stop proximity does not establish a usable passenger transfer, pedestrian connection, or interchange facility.",
                "No timetable, headway, frequency, passenger demand, traffic reliability, or service availability is inferred.",
                "Input source licensing and permission must be assessed separately; a stored source record is not proof of reuse rights.",
            ],
        },
        "summary": {
            "route_count": len(routes),
            "stop_observation_count": len(stop_rows),
            "total_route_length_m": _round(total_length),
            "timed_stop_observations": timed_stops,
            "untimed_stop_observations": len(stop_rows) - timed_stops,
            "duplicate_route_names": duplicate_names,
            "pairwise_route_comparisons": len(pairwise),
            "nearby_route_pairs_at_25m": sum(1 for row in pairwise if row["shorter_route_share_within_25m_pct"] > 0),
            "transfer_proximity_candidates_at_50m": len(transfer_candidates),
        },
        "routes": route_rows,
        "route_relationships": pairwise,
        "stop_observations": stop_rows,
        "transfer_proximity_candidates": transfer_candidates,
        "validation": {
            "status": "passed",
            "validator": "foundry-route-intelligence-critic@1.0.0",
            "findings": validation_findings,
            "unassessed": [
                "service frequency and timetable",
                "passenger demand",
                "operational transfer availability",
                "pedestrian network access",
                "route authority and currentness",
                "source licensing and reuse permission",
                "network-wide completeness",
            ],
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a reproducible Foundry route-network baseline analysis.")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args(argv)
    raw = args.input.read_bytes()
    document = json.loads(raw)
    report = analyse_route_network(
        document,
        run_id=args.run_id,
        input_sha256=hashlib.sha256(raw).hexdigest(),
    )
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "passed", "run_id": report["run_id"], "route_count": report["summary"]["route_count"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
