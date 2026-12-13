"""Source-quality audit for external road-network GeoJSON snapshots.

This audit is deliberately non-transforming: it reports provenance-critical gaps
without repairing IDs, guessing direction, or converting unknown access tags.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Any


_DIRECTION_VALUES = {
    "yes": "forward",
    "true": "forward",
    "1": "forward",
    "-1": "reverse",
    "no": "bidirectional",
    "false": "bidirectional",
    "0": "bidirectional",
}
_NAME_FIELDS = ("name", "name:en", "official_name", "alt_name", "ref")
_ACCESS_FIELDS = ("access", "vehicle", "motor_vehicle", "bus", "psv")
_GRADE_FIELDS = ("layer", "bridge", "tunnel")


def _line_parts(geometry: dict[str, Any]) -> list[Any]:
    kind = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if kind == "LineString":
        return [coordinates]
    if kind == "MultiLineString":
        return coordinates if isinstance(coordinates, list) else []
    return []


def audit_road_network_source(network: dict[str, Any]) -> dict[str, Any]:
    """Audit GeoJSON linework and OSM-style road tags without changing the input.

    Missing direction/access/turn data is reported as unknown, never interpreted
    as permission. Endpoint topology uses exact coordinate equality only; it does
    not snap near-coincident vertices or establish real-world connectivity.
    """
    if not isinstance(network, dict) or network.get("type") != "FeatureCollection":
        raise ValueError("network must be a GeoJSON FeatureCollection.")
    features = network.get("features")
    if not isinstance(features, list):
        raise ValueError("network.features must be an array.")

    geometry_counts: Counter[str] = Counter()
    tag_counts: Counter[str] = Counter()
    direction_counts: Counter[str] = Counter()
    endpoint_degrees: Counter[tuple[float, float]] = Counter()
    parent: dict[tuple[float, float], tuple[float, float]] = {}
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    missing_id_count = 0
    vertex_count = 0
    topology_part_count = 0
    coordinate_bounds = [math.inf, math.inf, -math.inf, -math.inf]

    def find(node: tuple[float, float]) -> tuple[float, float]:
        parent.setdefault(node, node)
        if parent[node] != node:
            parent[node] = find(parent[node])
        return parent[node]

    def union(left: tuple[float, float], right: tuple[float, float]) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    for index, feature in enumerate(features):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            errors.append({"feature_index": index, "code": "invalid_feature"})
            continue
        properties = feature.get("properties")
        if properties is None:
            properties = {}
        if not isinstance(properties, dict):
            errors.append({"feature_index": index, "code": "invalid_properties"})
            continue

        raw_id = feature.get("id")
        if raw_id is None:
            raw_id = properties.get("@id", properties.get("osm_way_id", properties.get("osm_id")))
        if raw_id is None or isinstance(raw_id, bool) or not str(raw_id).strip():
            missing_id_count += 1
            warnings.append({"feature_index": index, "code": "missing_stable_source_id"})
        else:
            source_id = str(raw_id).strip()
            if source_id in seen_ids:
                errors.append({
                    "feature_index": index,
                    "code": "duplicate_source_id",
                    "source_id": source_id,
                })
            seen_ids.add(source_id)

        geometry = feature.get("geometry")
        if not isinstance(geometry, dict):
            errors.append({"feature_index": index, "code": "missing_geometry"})
            continue
        kind = geometry.get("type")
        geometry_counts[str(kind)] += 1
        parts = _line_parts(geometry)
        if kind not in {"LineString", "MultiLineString"} or not parts:
            errors.append({"feature_index": index, "code": "unsupported_or_empty_line_geometry"})
            continue

        for part_index, part in enumerate(parts):
            if not isinstance(part, list) or len(part) < 2:
                errors.append({
                    "feature_index": index,
                    "part_index": part_index,
                    "code": "line_part_requires_two_vertices",
                })
                continue
            valid_part = True
            valid_points: list[tuple[float, float]] = []
            for point_index, point in enumerate(part):
                if not isinstance(point, (list, tuple)) or len(point) < 2:
                    errors.append({
                        "feature_index": index,
                        "part_index": part_index,
                        "point_index": point_index,
                        "code": "invalid_coordinate",
                    })
                    valid_part = False
                    continue
                lon, lat = point[0], point[1]
                if (
                    isinstance(lon, bool) or isinstance(lat, bool)
                    or not isinstance(lon, (int, float))
                    or not isinstance(lat, (int, float))
                    or not math.isfinite(float(lon))
                    or not math.isfinite(float(lat))
                    or not -180 <= lon <= 180
                    or not -90 <= lat <= 90
                ):
                    errors.append({
                        "feature_index": index,
                        "part_index": part_index,
                        "point_index": point_index,
                        "code": "coordinate_outside_wgs84_domain",
                    })
                    valid_part = False
                    continue
                point_xy = (float(lon), float(lat))
                valid_points.append(point_xy)
                vertex_count += 1
                coordinate_bounds[0] = min(coordinate_bounds[0], point_xy[0])
                coordinate_bounds[1] = min(coordinate_bounds[1], point_xy[1])
                coordinate_bounds[2] = max(coordinate_bounds[2], point_xy[0])
                coordinate_bounds[3] = max(coordinate_bounds[3], point_xy[1])

            if valid_part and len(valid_points) == len(part):
                start, end = valid_points[0], valid_points[-1]
                endpoint_degrees[start] += 1
                endpoint_degrees[end] += 1
                union(start, end)
                topology_part_count += 1

        for field in (*_NAME_FIELDS, *_ACCESS_FIELDS, *_GRADE_FIELDS):
            value = properties.get(field)
            if value is not None and value != "":
                tag_counts[field] += 1

        raw_direction = properties.get("oneway", properties.get("one_way"))
        if raw_direction is None:
            direction_counts["unknown"] += 1
        else:
            normalized = str(raw_direction).strip().lower()
            direction_counts[_DIRECTION_VALUES.get(normalized, "unrecognized")] += 1

    if missing_id_count:
        warnings.append({
            "code": "stable_source_ids_incomplete",
            "feature_count": missing_id_count,
        })
    if direction_counts["unrecognized"]:
        warnings.append({
            "code": "unrecognized_direction_values",
            "feature_count": direction_counts["unrecognized"],
        })
    if direction_counts["unknown"]:
        warnings.append({
            "code": "direction_unknown",
            "feature_count": direction_counts["unknown"],
        })

    roots = {find(node) for node in endpoint_degrees}
    topology = {
        "valid_line_part_count": topology_part_count,
        "unique_endpoint_count": len(endpoint_degrees),
        "degree_one_endpoint_count": sum(
            1 for degree in endpoint_degrees.values() if degree == 1
        ),
        "exact_coordinate_component_count": len(roots),
        "method": "exact_2d_endpoint_coordinate_equality_no_snapping",
    }
    if endpoint_degrees:
        warnings.append({
            "code": "endpoint_topology_is_diagnostic_only",
            "message": (
                "Exact endpoint matching can miss near-coincident joins and "
                "cannot detect crossings, grade separation, or legal connectivity."
            ),
        })

    bounds = None if vertex_count == 0 else {
        "west": coordinate_bounds[0],
        "south": coordinate_bounds[1],
        "east": coordinate_bounds[2],
        "north": coordinate_bounds[3],
    }
    return {
        "status": "rejected" if errors else "ready_for_review",
        "source_feature_count": len(features),
        "geometry_type_counts": dict(sorted(geometry_counts.items())),
        "vertex_count": vertex_count,
        "coordinate_bounds_wgs84": bounds,
        "endpoint_topology": topology,
        "stable_source_id_count": len(seen_ids),
        "missing_stable_source_id_count": missing_id_count,
        "tag_coverage_counts": dict(sorted(tag_counts.items())),
        "direction_value_counts": dict(sorted(direction_counts.items())),
        "errors": errors,
        "warnings": warnings,
        "limitations": [
            "This is a structural and tag-coverage audit, not proof of source completeness or positional accuracy.",
            "Unknown access and direction remain unknown; no legal movement permission is inferred.",
            "Turn restrictions are not verified by this GeoJSON feature audit.",
            "Endpoint topology uses exact 2D coordinate equality without snapping; it is not a routable graph or a connectivity approval.",
            "A valid source snapshot does not establish road state on the Gazette publication date.",
        ],
    }
