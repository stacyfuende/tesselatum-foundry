#!/usr/bin/env python3
"""Build two bounded Nairobi route-import pilots without calling a routing API.

Inputs:
  * DigitalMatatus GTFS ZIP (2019 feed; historical reference only)
  * TUMI Nairobi street_edges.geojson (OSM extract, April 2025)

Outputs one network/stops pair per selected GTFS route plus a provenance manifest.
The script never calls /v1/network/routes or any external routing provider.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from tessellatum_foundry.planning.network_design import design_candidate_corridors
from tessellatum_foundry.planning.network_import import prepare_stop_graph
from shapely.geometry import LineString, shape


MAX_FEATURES = 1000
MAX_VERTICES = 5000
CORRIDOR_BUFFER_M = 300.0


def read_csv(zf: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    with zf.open(name) as raw:
        return list(csv.DictReader(line.decode("utf-8-sig") for line in raw))


def safe_id(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_")[:80] or "route"


def choose_two_routes(zf: zipfile.ZipFile) -> list[tuple[str, str, str, list[dict[str, str]]]]:
    routes = {r["route_id"]: r for r in read_csv(zf, "routes.txt")}
    trips = read_csv(zf, "trips.txt")
    stop_times = read_csv(zf, "stop_times.txt")
    trip_by_id = {t["trip_id"]: t for t in trips}
    by_trip: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in stop_times:
        by_trip[row["trip_id"]].append(row)

    candidates = []
    for trip_id, rows in by_trip.items():
        trip = trip_by_id.get(trip_id)
        if not trip or not trip.get("shape_id") or trip["route_id"] not in routes:
            continue
        ordered = sorted(rows, key=lambda x: int(x.get("stop_sequence") or 0))
        if len(ordered) < 2:
            continue
        candidates.append((trip["route_id"], trip["shape_id"], trip_id, ordered))
    # One representative trip per route: most stop visits, then stable ID.
    best: dict[str, tuple[str, str, str, list[dict[str, str]]]] = {}
    for item in candidates:
        route_id = item[0]
        if route_id not in best or (
            len(item[3]), item[2]
        ) > (len(best[route_id][3]), best[route_id][2]):
            best[route_id] = item
    ranked = sorted(best.values(), key=lambda x: (-len(x[3]), x[0]))
    if len(ranked) < 2:
        raise ValueError("GTFS feed contains fewer than two routes with a shaped trip and at least two stops.")
    return ranked[:2]


def read_shapes(zf: zipfile.ZipFile) -> dict[str, LineString]:
    points: dict[str, list[tuple[int, float, float]]] = defaultdict(list)
    for row in read_csv(zf, "shapes.txt"):
        points[row["shape_id"]].append(
            (int(row["shape_pt_sequence"]), float(row["shape_pt_lon"]), float(row["shape_pt_lat"]))
        )
    result = {}
    for shape_id, values in points.items():
        coords = [(lon, lat) for _, lon, lat in sorted(values)]
        if len(coords) >= 2:
            line = LineString(coords)
            if line.is_valid and line.length > 0:
                result[shape_id] = line
    return result


def normalize_oneway(feature: dict[str, Any]) -> dict[str, Any]:
    """Normalize common OSM oneway values; -1 reverses geometry into travel direction."""
    copied = json.loads(json.dumps(feature))
    props = copied.get("properties") or {}
    value = props.get("oneway", props.get("one_way", False))
    if isinstance(value, bool):
        props["one_way"] = value
    elif str(value).lower() in {"yes", "true", "1"}:
        props["one_way"] = True
    elif str(value).lower() in {"no", "false", "0", "", "none"}:
        props["one_way"] = False
    elif str(value).lower() == "-1":
        props["one_way"] = True
        geom = copied.get("geometry") or {}
        if geom.get("type") == "LineString":
            geom["coordinates"] = list(reversed(geom["coordinates"]))
        elif geom.get("type") == "MultiLineString":
            geom["coordinates"] = [list(reversed(part)) for part in geom["coordinates"]]
    else:
        # Unknown encodings must not silently become a permitted direction.
        props["one_way"] = False
        props["oneway_source_value"] = str(value)
    copied["properties"] = props
    return copied


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gtfs", required=True, type=Path, help="DigitalMatatus GTFS ZIP")
    parser.add_argument("--street-edges", required=True, type=Path, help="TUMI street_edges.geojson")
    parser.add_argument("--out", type=Path, default=Path("artifacts/nairobi-two-route-pilot"))
    args = parser.parse_args()

    with zipfile.ZipFile(args.gtfs) as zf:
        route_rows = {r["route_id"]: r for r in read_csv(zf, "routes.txt")}
        stop_rows = {s["stop_id"]: s for s in read_csv(zf, "stops.txt")}
        selected = choose_two_routes(zf)
        shapes = read_shapes(zf)

    source = json.loads(args.street_edges.read_text(encoding="utf-8"))
    if source.get("type") != "FeatureCollection":
        raise ValueError("street_edges input must be a GeoJSON FeatureCollection.")
    args.out.mkdir(parents=True, exist_ok=True)
    summary = {
        "pilot": "Nairobi two-route network preparation",
        "routing_api_calls": 0,
        "foundry_http_api_calls": 0,
        "routing_api_policy": "No provider route calculation is performed by this preparation script.",
        "method": "Select two GTFS routes with the most unique stop visits in their longest shaped representative trip; prepare each independently using TUMI street edges within a 300 m route-shape corridor.",
        "limitations": [
            "The DigitalMatatus feed is historical (service through 2020), not a current service inventory.",
            "Street-edge inclusion is based on intersection with the route-shape corridor; source features are retained whole.",
            "Unknown one-way encodings are retained as metadata and treated as bidirectional for this exploratory graph; review them before operational use.",
            "A prepared candidate is a distance-based graph sequence, not an operational transit route or travel-time estimate."
        ],
        "sources": [
            {
                "name": "TUMI Geodata layers, Nairobi, Kenya, 2025",
                "reference_period": "2025-04-09/2025-04-16",
                "extraction": "OpenStreetMap mid-April 2025",
                "licence": "ODbL-1.0",
                "role": "street network",
                "input_file": args.street_edges.name,
            },
            {
                "name": "DigitalMatatus GTFS",
                "service_period": "2019-01-01/2020-12-31",
                "role": "historical route shapes and stop references",
                "input_file": args.gtfs.name,
                "warning": "Historical feed; not evidence of current service or timetables.",
            },
        ],
        "routes": [],
    }

    for route_id, shape_id, trip_id, visits in selected:
        route_shape = shapes.get(shape_id)
        if route_shape is None:
            raise ValueError(f"Selected GTFS shape {shape_id} for route {route_id} is missing.")
        # Local metric buffer; route shape is used only to select nearby street edges.
        from pyproj import CRS, Transformer
        from shapely.ops import transform as shp_transform
        lon0, lat0 = route_shape.centroid.x, route_shape.centroid.y
        local = CRS.from_proj4(f"+proj=aeqd +lat_0={lat0} +lon_0={lon0} +datum=WGS84 +units=m +no_defs")
        fwd = Transformer.from_crs("EPSG:4326", local, always_xy=True).transform
        corridor = shp_transform(fwd, route_shape).buffer(CORRIDOR_BUFFER_M)
        selected_features = []
        vertices = 0
        for index, raw_feature in enumerate(source.get("features", [])):
            if not isinstance(raw_feature, dict) or not raw_feature.get("geometry"):
                continue
            geom = shape(raw_feature["geometry"])
            if geom.geom_type not in {"LineString", "MultiLineString"} or not geom.is_valid:
                continue
            if not shp_transform(fwd, geom).intersects(corridor):
                continue
            feature = normalize_oneway(raw_feature)
            coords = feature["geometry"].get("coordinates", [])
            parts = [coords] if feature["geometry"]["type"] == "LineString" else coords
            count = sum(len(part) for part in parts)
            if len(selected_features) + 1 > MAX_FEATURES or vertices + count > MAX_VERTICES:
                raise ValueError(
                    f"Route {route_id} corridor exceeds importer limits; reduce the pilot corridor "
                    "or prepare a smaller source extract. No features were silently dropped."
                )
            if feature.get("id") is None:
                feature["id"] = f"tumi-street-{index}"
            selected_features.append(feature)
            vertices += count
        if not selected_features:
            raise ValueError(f"No TUMI street edges intersect the 300 m corridor for route {route_id}.")

        stop_features = []
        seen = set()
        for visit in visits:
            stop_id = visit["stop_id"]
            stop = stop_rows.get(stop_id)
            if not stop or stop_id in seen:
                continue
            seen.add(stop_id)
            stop_features.append({
                "type": "Feature",
                "id": stop_id,
                "geometry": {"type": "Point", "coordinates": [float(stop["stop_lon"]), float(stop["stop_lat"])]},
                "properties": {"name": stop.get("stop_name") or stop_id, "gtfs_stop_id": stop_id},
            })
        if not 2 <= len(stop_features) <= 50:
            raise ValueError(
                f"Route {route_id} has {len(stop_features)} unique stops; importer requires 2–50. "
                "Select a shorter representative trip rather than truncating stops."
            )

        stem = safe_id(route_id)
        network_doc = {"type": "FeatureCollection", "features": selected_features}
        stops_doc = {"type": "FeatureCollection", "features": stop_features}
        (args.out / f"{stem}-network.geojson").write_text(json.dumps(network_doc), encoding="utf-8")
        (args.out / f"{stem}-stops.geojson").write_text(json.dumps(stops_doc), encoding="utf-8")

        # Run graph preparation and candidate sequencing locally. No HTTP or
        # external routing-provider calls are made by this pilot.
        prepared = prepare_stop_graph(network_doc, stops_doc, snap_tolerance_m=100.0)
        if len(prepared["links"]) > 2000:
            raise ValueError(
                f"Route {route_id} produced {len(prepared['links'])} directed stop links; "
                "the preview planner accepts at most 2000. Use a shorter pilot trip."
            )
        required_ids = [feature["id"] for feature in stop_features[1:-1]]
        if prepared["links"]:
            candidate = design_candidate_corridors({
                "stops": [
                    {"stop_id": stop["stop_id"], "name": stop["name"]}
                    for stop in prepared["stops"]
                ],
                "links": prepared["links"],
                "terminal_pairs": [{
                    "origin_stop_id": stop_features[0]["id"],
                    "destination_stop_id": stop_features[-1]["id"],
                }],
                "required_stop_ids": required_ids,
            })
        else:
            candidate = {
                "status": "no_candidate",
                "candidates": [],
                "limitations": ["No directed stop-to-stop links were reachable in the prepared graph."],
            }
        (args.out / f"{stem}-prepared-graph.json").write_text(
            json.dumps(prepared, indent=2), encoding="utf-8"
        )
        (args.out / f"{stem}-candidate.json").write_text(
            json.dumps(candidate, indent=2), encoding="utf-8"
        )
        route = route_rows[route_id]
        summary["routes"].append({
            "route_id": route_id,
            "route_short_name": route.get("route_short_name", ""),
            "route_long_name": route.get("route_long_name", ""),
            "trip_id": trip_id,
            "shape_id": shape_id,
            "unique_stop_count": len(stop_features),
            "street_feature_count": len(selected_features),
            "street_vertex_count": vertices,
            "unknown_oneway_encoding_count": sum(
                1 for feature in selected_features
                if "oneway_source_value" in (feature.get("properties") or {})
            ),
            "corridor_buffer_m": CORRIDOR_BUFFER_M,
            "files": [
                f"{stem}-network.geojson",
                f"{stem}-stops.geojson",
                f"{stem}-prepared-graph.json",
                f"{stem}-candidate.json",
            ],
            "graph_diagnostics": prepared["diagnostics"],
            "candidate_status": candidate["status"],
            "candidate_route_count": sum(
                1 for item in candidate["candidates"] if item["status"] == "candidate"
            ),
            "route_shape_role": "corridor selection only; not used as street routing geometry",
        })

    (args.out / "manifest.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
