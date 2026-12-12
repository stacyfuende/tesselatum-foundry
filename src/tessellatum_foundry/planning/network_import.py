"""Prepare a stop-link graph from explicit GeoJSON linework.

Only shared line vertices form network junctions. Geometric crossings are not
noded automatically; callers must provide topologically connected linework.
"""
from __future__ import annotations

import heapq
import math
from collections import defaultdict
from typing import Any


class NetworkImportError(ValueError):
    """Invalid or unsupported network import input."""


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise NetworkImportError(f"{label} must be numeric.")
    value = float(value)
    if not math.isfinite(value):
        raise NetworkImportError(f"{label} must be finite.")
    return value


def _distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (*a, *b))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 6_371_008.8 * 2 * math.asin(min(1.0, math.sqrt(h)))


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


def _shortest_paths(graph, origin):
    distances = {origin: 0.0}
    queue = [(0.0, origin)]
    while queue:
        cost, current = heapq.heappop(queue)
        if cost > distances.get(current, math.inf):
            continue
        for neighbour, weight in graph.get(current, ()):
            candidate = cost + weight
            if candidate < distances.get(neighbour, math.inf):
                distances[neighbour] = candidate
                heapq.heappush(queue, (candidate, neighbour))
    return distances


def prepare_stop_graph(
    network: dict[str, Any],
    stops: dict[str, Any],
    *,
    snap_tolerance_m: float = 100.0,
) -> dict[str, Any]:
    """Convert connected GeoJSON linework into directed stop-to-stop cost links.

    Distances are WGS84 geodesic segment lengths. Stops snap to the nearest
    explicit line vertex, never to an inferred intersection or arbitrary segment.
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

    graph: dict[tuple[float, float], list[tuple[tuple[float, float], float]]] = defaultdict(list)
    vertices: set[tuple[float, float]] = set()
    vertex_count = 0
    for index, feature in enumerate(line_features):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise NetworkImportError(f"network.features[{index}] must be a GeoJSON Feature.")
        geometry = feature.get("geometry") or {}
        if not isinstance(geometry, dict):
            raise NetworkImportError(f"network.features[{index}].geometry must be an object.")
        kind = geometry.get("type")
        if kind == "LineString":
            lines = [geometry.get("coordinates")]
        elif kind == "MultiLineString":
            lines = geometry.get("coordinates")
        else:
            raise NetworkImportError(f"network.features[{index}] must be LineString or MultiLineString.")
        properties = feature.get("properties") or {}
        if not isinstance(properties, dict):
            raise NetworkImportError(f"network.features[{index}].properties must be an object.")
        one_way = properties.get("one_way", False)
        if not isinstance(one_way, bool):
            raise NetworkImportError(f"network.features[{index}].properties.one_way must be boolean.")
        if not isinstance(lines, list):
            raise NetworkImportError(f"network.features[{index}] has invalid coordinates.")
        for part in lines:
            if not isinstance(part, list) or len(part) < 2:
                raise NetworkImportError(f"network.features[{index}] line parts need at least two vertices.")
            coords = [_coordinate(point, f"network.features[{index}]") for point in part]
            vertex_count += len(coords)
            if vertex_count > 5000:
                raise NetworkImportError("Network input exceeds 5000 explicit vertices.")
            vertices.update(coords)
            for a, b in zip(coords, coords[1:]):
                weight = _distance_m(a, b)
                if weight <= 0:
                    raise NetworkImportError("Network linework cannot contain zero-length segments.")
                graph[a].append((b, weight))
                if not one_way:
                    graph[b].append((a, weight))

    if len(vertices) < 2:
        raise NetworkImportError("Network must contain at least two distinct vertices.")
    parsed_stops = []
    seen_ids = set()
    for index, feature in enumerate(stop_features):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise NetworkImportError(f"stops.features[{index}] must be a GeoJSON Feature.")
        geometry = feature.get("geometry") or {}
        if not isinstance(geometry, dict) or geometry.get("type") != "Point":
            raise NetworkImportError(f"stops.features[{index}] must have Point geometry.")
        stop_id = _feature_id(feature, index)
        if stop_id in seen_ids:
            raise NetworkImportError(f"Duplicate stop id: {stop_id}.")
        seen_ids.add(stop_id)
        point = _coordinate(geometry.get("coordinates"), f"stops.features[{index}]")
        nearest = min(vertices, key=lambda vertex: _distance_m(point, vertex))
        snap_distance = _distance_m(point, nearest)
        if snap_distance > tolerance:
            raise NetworkImportError(
                f"Stop {stop_id} is {snap_distance:.1f} m from the network, beyond snap tolerance."
            )
        properties = feature.get("properties") or {}
        if not isinstance(properties, dict):
            raise NetworkImportError(f"stops.features[{index}].properties must be an object.")
        name = properties.get("name", stop_id)
        if not isinstance(name, str) or not name.strip():
            raise NetworkImportError(f"stops.features[{index}].properties.name must be a non-empty string.")
        parsed_stops.append({
            "stop_id": stop_id,
            "name": name.strip(),
            "snapped_coordinate": [nearest[0], nearest[1]],
            "snap_distance_m": round(snap_distance, 3),
            "vertex": nearest,
        })

    links = []
    for stop in parsed_stops:
        distances = _shortest_paths(graph, stop["vertex"])
        for destination in parsed_stops:
            if destination["stop_id"] == stop["stop_id"]:
                continue
            cost = distances.get(destination["vertex"])
            if cost is not None:
                links.append({
                    "from_stop_id": stop["stop_id"],
                    "to_stop_id": destination["stop_id"],
                    "cost_m": round(cost, 3),
                    "one_way": True,
                })

    public_stops = [
        {key: value for key, value in stop.items() if key != "vertex"}
        for stop in parsed_stops
    ]
    return {
        "status": "prepared",
        "stops": [{"stop_id": stop["stop_id"], "name": stop["name"]} for stop in public_stops],
        "links": links,
        "diagnostics": {
            "source_feature_count": len(line_features),
            "explicit_vertex_count": vertex_count,
            "unique_vertex_count": len(vertices),
            "snapped_stop_count": len(public_stops),
            "reachable_directed_link_count": len(links),
            "unreachable_stop_pairs": len(public_stops) * (len(public_stops) - 1) - len(links),
            "maximum_snap_distance_m": max(stop["snap_distance_m"] for stop in public_stops),
        },
        "limitations": [
            "Only identical explicit line vertices are connected; crossing lines are not noded automatically.",
            "Stops snap to the nearest explicit vertex, not to the nearest segment.",
            "Link costs are geodesic distances along supplied vertices, not travel times or verified road costs.",
            "One-way behavior is taken only from a boolean feature property named one_way.",
            "This prepares candidate stop sequences; it does not prove legal access, demand, service feasibility, or transfer quality.",
            "Send candidate stop sequences to network.route for provider-derived geometry and leg metrics.",
        ],
    }
