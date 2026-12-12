"""Prepare a directed stop-link graph from regional GeoJSON linework.

Shapely nodes geometric intersections and projects stops onto nearby segments.
The caller must still supply authoritative, access-filtered network data.
"""
from __future__ import annotations

import heapq
import math
from collections import defaultdict
from typing import Any

from pyproj import CRS, Geod, Transformer
from shapely.geometry import LineString, Point
from shapely.ops import substring, transform, unary_union


class NetworkImportError(ValueError):
    """Invalid or unsupported network import input."""


_GEOD = Geod(ellps="WGS84")


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise NetworkImportError(f"{label} must be numeric.")
    value = float(value)
    if not math.isfinite(value):
        raise NetworkImportError(f"{label} must be finite.")
    return value


def _coordinate(value: Any, label: str) -> tuple[float, float]:
    if not isinstance(value, list) or len(value) < 2:
        raise NetworkImportError(f"{label} must be a [longitude, latitude] coordinate.")
    lon, lat = _number(value[0], f"{label} longitude"), _number(value[1], f"{label} latitude")
    if not -180 <= lon <= 180 or not -90 <= lat <= 90:
        raise NetworkImportError(f"{label} is outside the WGS84 coordinate domain.")
    return lon, lat


def _feature_id(feature: dict[str, Any], index: int) -> str:
    value = feature.get("id")
    if value is None:
        properties = feature.get("properties") or {}
        if not isinstance(properties, dict):
            raise NetworkImportError(f"stops.features[{index}].properties must be an object.")
        value = properties.get("stop_id")
    if not isinstance(value, (str, int)) or isinstance(value, bool) or not str(value).strip():
        raise NetworkImportError(f"stops.features[{index}] needs a stable id.")
    return str(value).strip()


def _xy(point: Point) -> tuple[float, float]:
    return float(point.x), float(point.y)


def _node_key(x: float, y: float) -> tuple[float, float]:
    """Canonicalize projected graph vertices to micrometre precision."""
    return round(float(x), 6), round(float(y), 6)


def _edge_distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return abs(_GEOD.inv(a[0], a[1], b[0], b[1])[2])


def _shortest_paths(graph, origin):
    distances = {origin: 0.0}
    lineage = {origin: ()}
    queue = [(0.0, origin)]
    while queue:
        cost, current = heapq.heappop(queue)
        if cost > distances.get(current, math.inf):
            continue
        for neighbour, weight, source_id in graph.get(current, ()):
            candidate = cost + weight
            if candidate < distances.get(neighbour, math.inf):
                distances[neighbour] = candidate
                lineage[neighbour] = (*lineage[current], source_id)
                heapq.heappush(queue, (candidate, neighbour))
    return distances, lineage


def prepare_stop_graph(
    network: dict[str, Any],
    stops: dict[str, Any],
    *,
    snap_tolerance_m: float = 100.0,
) -> dict[str, Any]:
    """Node a regional line network, snap stops to segments, and return directed links.

    Geometry is projected to a local azimuthal-equidistant CRS for topology and
    snapping. Edge costs are WGS84 geodesic metres. One-way direction follows
    each source line's coordinate order.
    """
    tolerance = _number(snap_tolerance_m, "snap_tolerance_m")
    if not 0 < tolerance <= 250:
        raise NetworkImportError("snap_tolerance_m must be greater than 0 and at most 250.")
    if not isinstance(network, dict) or network.get("type") != "FeatureCollection":
        raise NetworkImportError("network must be a GeoJSON FeatureCollection.")
    if not isinstance(stops, dict) or stops.get("type") != "FeatureCollection":
        raise NetworkImportError("stops must be a GeoJSON FeatureCollection.")
    line_features, stop_features = network.get("features"), stops.get("features")
    if not isinstance(line_features, list) or not 1 <= len(line_features) <= 1000:
        raise NetworkImportError("network must contain 1–1000 line features.")
    if not isinstance(stop_features, list) or not 2 <= len(stop_features) <= 50:
        raise NetworkImportError("stops must contain 2–50 point features.")

    source_lines = []
    all_coords = []
    vertex_count = 0
    for index, feature in enumerate(line_features):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise NetworkImportError(f"network.features[{index}] must be a GeoJSON Feature.")
        geometry = feature.get("geometry")
        properties = feature.get("properties") or {}
        if not isinstance(geometry, dict) or not isinstance(properties, dict):
            raise NetworkImportError(f"network.features[{index}] geometry and properties must be objects.")
        kind = geometry.get("type")
        if kind not in {"LineString", "MultiLineString"}:
            raise NetworkImportError(f"network.features[{index}] must be LineString or MultiLineString.")
        one_way = properties.get("one_way", False)
        if not isinstance(one_way, bool):
            raise NetworkImportError(f"network.features[{index}].properties.one_way must be boolean.")
        raw = geometry.get("coordinates")
        parts = [raw] if kind == "LineString" else raw
        if not isinstance(parts, list) or not parts:
            raise NetworkImportError(f"network.features[{index}] has invalid coordinates.")
        for part in parts:
            if not isinstance(part, list) or len(part) < 2:
                raise NetworkImportError(f"network.features[{index}] line parts need at least two vertices.")
            coords = [_coordinate(point, f"network.features[{index}]") for point in part]
            vertex_count += len(coords)
            if vertex_count > 5000:
                raise NetworkImportError("Network input exceeds 5000 explicit vertices.")
            line = LineString(coords)
            if line.is_empty or line.length == 0 or not line.is_valid:
                raise NetworkImportError(f"network.features[{index}] contains invalid or zero-length linework.")
            source_lines.append((line, one_way, str(feature.get("id", f"feature-{index}"))))
            all_coords.extend(coords)

    if not all_coords:
        raise NetworkImportError("Network must contain line coordinates.")
    lon0 = sum(point[0] for point in all_coords) / len(all_coords)
    lat0 = sum(point[1] for point in all_coords) / len(all_coords)
    if max(point[0] for point in all_coords) - min(point[0] for point in all_coords) > 5:
        raise NetworkImportError("Network spans more than 5 degrees longitude; split it into regional imports.")
    if max(point[1] for point in all_coords) - min(point[1] for point in all_coords) > 5:
        raise NetworkImportError("Network spans more than 5 degrees latitude; split it into regional imports.")
    local_crs = CRS.from_proj4(
        f"+proj=aeqd +lat_0={lat0} +lon_0={lon0} +datum=WGS84 +units=m +no_defs"
    )
    forward = Transformer.from_crs("EPSG:4326", local_crs, always_xy=True).transform
    inverse = Transformer.from_crs(local_crs, "EPSG:4326", always_xy=True).transform
    projected_lines = [(transform(forward, line), one_way, source_id)
                       for line, one_way, source_id in source_lines]

    stop_records = []
    seen_ids = set()
    for index, feature in enumerate(stop_features):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise NetworkImportError(f"stops.features[{index}] must be a GeoJSON Feature.")
        geometry = feature.get("geometry")
        properties = feature.get("properties") or {}
        if not isinstance(geometry, dict) or geometry.get("type") != "Point" or not isinstance(properties, dict):
            raise NetworkImportError(f"stops.features[{index}] must have Point geometry and object properties.")
        stop_id = _feature_id(feature, index)
        if stop_id in seen_ids:
            raise NetworkImportError(f"Duplicate stop id: {stop_id}.")
        seen_ids.add(stop_id)
        coordinate = _coordinate(geometry.get("coordinates"), f"stops.features[{index}]")
        name = properties.get("name", stop_id)
        if not isinstance(name, str) or not name.strip():
            raise NetworkImportError(f"stops.features[{index}].properties.name must be a non-empty string.")
        stop_records.append((stop_id, name.strip(), Point(*forward(*coordinate))))

    # unary_union nodes true geometric intersections. Its vertices are then
    # inserted into each original directed source line before edge creation.
    noded = unary_union([line for line, _, _ in projected_lines])
    noded_vertices = set()
    geometries = list(noded.geoms) if hasattr(noded, "geoms") else [noded]
    for geometry in geometries:
        if isinstance(geometry, LineString):
            noded_vertices.update((float(x), float(y)) for x, y in geometry.coords)

    snap_records = []
    split_points_by_line = [[] for _ in projected_lines]
    for stop_id, name, point in stop_records:
        nearest_line = min((line for line, _, _ in projected_lines), key=lambda line: line.distance(point))
        distance = nearest_line.distance(point)
        if distance > tolerance:
            raise NetworkImportError(
                f"Stop {stop_id} is {distance:.1f} m from the network, beyond snap tolerance."
            )
        snapped = nearest_line.interpolate(nearest_line.project(point))
        snapped_xy = _xy(snapped)
        # Attach a stop to every coincident source line so shared junctions
        # and overlapping carriageways retain their actual graph connectivity.
        attached = 0
        for line_index, (line, _, _) in enumerate(projected_lines):
            if line.distance(snapped) <= 0.01:
                split_points_by_line[line_index].append(snapped)
                attached += 1
        if not attached:
            raise NetworkImportError(f"Stop {stop_id} could not be attached to a source line.")
        lon, lat = inverse(*snapped_xy)
        snap_records.append({
            "stop_id": stop_id,
            "name": name,
            "snapped_coordinate": [lon, lat],
            "snap_distance_m": round(distance, 3),
            "vertex": _node_key(*snapped_xy),
        })

    graph = defaultdict(list)
    for line_index, (line, one_way, source_id) in enumerate(projected_lines):
        points = [Point(x, y) for x, y in noded_vertices if line.distance(Point(x, y)) <= 0.01]
        points.extend(split_points_by_line[line_index])
        # Split by linear measure rather than passing a MultiPoint splitter to
        # GEOS. The latter can silently leave a line unsplit when one splitter
        # point differs by floating-point noise after projection/noding.
        measures = [0.0, line.length]
        for point in points:
            if line.distance(point) <= 0.01:
                measures.append(line.project(point))
        cuts = []
        for measure in sorted(measures):
            if not cuts or measure - cuts[-1] > 1e-6:
                cuts.append(measure)
        pieces = [
            substring(line, start, end)
            for start, end in zip(cuts, cuts[1:])
            if end - start > 1e-6
        ]
        for piece in pieces:
            if not isinstance(piece, LineString) or piece.length <= 0:
                continue
            coords = list(piece.coords)
            for a_xy, b_xy in zip(coords, coords[1:]):
                a = _node_key(*a_xy)
                b = _node_key(*b_xy)
                a_lonlat, b_lonlat = inverse(*a), inverse(*b)
                weight = _edge_distance(a_lonlat, b_lonlat)
                if weight <= 0:
                    continue
                graph[a].append((b, weight, source_id))
                if not one_way:
                    graph[b].append((a, weight, source_id))

    public_stops = [{key: value for key, value in stop.items() if key != "vertex"}
                    for stop in snap_records]
    links = []
    for stop in snap_records:
        distances, lineage = _shortest_paths(graph, stop["vertex"])
        for destination in snap_records:
            if destination["stop_id"] == stop["stop_id"]:
                continue
            cost = distances.get(destination["vertex"])
            if cost is not None:
                links.append({
                    "from_stop_id": stop["stop_id"],
                    "to_stop_id": destination["stop_id"],
                    "cost_m": round(cost, 3),
                    "one_way": True,
                    "source_feature_ids": list(dict.fromkeys(lineage[destination["vertex"]])),
                })

    return {
        "status": "prepared",
        "stops": public_stops,
        "links": links,
        "diagnostics": {
            "source_feature_count": len(line_features),
            "explicit_vertex_count": vertex_count,
            "noded_vertex_count": len(noded_vertices),
            "snapped_stop_count": len(public_stops),
            "reachable_directed_link_count": len(links),
            "unreachable_stop_pairs": len(public_stops) * (len(public_stops) - 1) - len(links),
            "maximum_snap_distance_m": max(stop["snap_distance_m"] for stop in public_stops),
        },
        "limitations": [
            "Topology is noded in a local azimuthal-equidistant projection; imports spanning more than five degrees are rejected.",
            "Stops snap to the nearest line segment; nearby parallel roads can still require an explicit access-side or network-edge selector.",
            "Costs are geodesic segment distances, not travel times or verified road costs.",
            "Direction is read only from a boolean one_way property and follows source coordinate order.",
            "No access restrictions, turn restrictions, pedestrian transfer paths, service availability, demand, capacity, or licensing rights are inferred.",
            "Per-link source feature IDs identify contributing input features but do not replace dataset-level licence, version, extraction-date, or attribution records.",
        ],
    }
