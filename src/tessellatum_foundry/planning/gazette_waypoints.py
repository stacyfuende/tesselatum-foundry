"""Reviewable snapping of approved Gazette waypoint references to road linework."""
from __future__ import annotations

import math
from typing import Any

from pyproj import CRS, Transformer
from shapely.geometry import LineString, Point
from shapely.ops import transform


class GazetteWaypointError(ValueError):
    """Invalid waypoint or road-network input."""


def resolve_waypoint_snaps(
    parsed_route: dict[str, Any], network: dict[str, Any]
) -> dict[str, Any]:
    """Locate approved intermediate points; do not select a route path or accept anchors."""
    if not isinstance(parsed_route, dict) or not isinstance(parsed_route.get("route"), dict):
        raise GazetteWaypointError("parsed_route must contain route metadata.")
    if not isinstance(network, dict) or network.get("type") != "FeatureCollection":
        raise GazetteWaypointError("network must be a GeoJSON FeatureCollection.")
    anchors = parsed_route["route"].get("instruction_anchors", [])
    if not isinstance(anchors, list) or len(anchors) > 100:
        raise GazetteWaypointError("route.instruction_anchors must be a list of at most 100 points.")
    if not anchors:
        return {"status": "no_waypoint_anchors", "waypoints": []}

    raw_lines, all_coords, seen_ids = [], [], set()
    for index, feature in enumerate(network.get("features", [])):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise GazetteWaypointError(f"network.features[{index}] must be a Feature.")
        geometry, props = feature.get("geometry") or {}, feature.get("properties") or {}
        if geometry.get("type") not in {"LineString", "MultiLineString"}:
            continue
        fid = feature.get("id", props.get("osm_id", props.get("id")))
        if fid is None or not str(fid).strip():
            raise GazetteWaypointError(f"network.features[{index}] needs a stable feature id.")
        fid = str(fid)
        if fid in seen_ids:
            raise GazetteWaypointError(f"Duplicate network feature id: {fid}.")
        seen_ids.add(fid)
        raw = geometry.get("coordinates")
        parts = [raw] if geometry["type"] == "LineString" else raw
        if not isinstance(parts, list):
            raise GazetteWaypointError(f"Network feature {fid} has invalid coordinates.")
        for part in parts:
            if not isinstance(part, list) or len(part) < 2:
                raise GazetteWaypointError(f"Network feature {fid} needs at least two vertices.")
            coords = []
            for pair in part:
                if (
                    not isinstance(pair, (list, tuple))
                    or len(pair) < 2
                    or isinstance(pair[0], bool)
                    or isinstance(pair[1], bool)
                    or not isinstance(pair[0], (int, float))
                    or not isinstance(pair[1], (int, float))
                ):
                    raise GazetteWaypointError(f"Network feature {fid} has an invalid coordinate.")
                lon, lat = float(pair[0]), float(pair[1])
                if (
                    not math.isfinite(lon)
                    or not math.isfinite(lat)
                    or not -180 <= lon <= 180
                    or not -90 <= lat <= 90
                ):
                    raise GazetteWaypointError(f"Network feature {fid} has a coordinate outside WGS84.")
                coords.append((lon, lat))
                all_coords.append((lon, lat))
            line = LineString(coords)
            if line.is_empty or line.length == 0 or not line.is_valid:
                raise GazetteWaypointError(f"Network feature {fid} has invalid linework.")
            raw_lines.append((fid, line, props))
    if not raw_lines:
        raise GazetteWaypointError("Network contains no usable linework.")
    if (
        max(x for x, _ in all_coords) - min(x for x, _ in all_coords) > 5
        or max(y for _, y in all_coords) - min(y for _, y in all_coords) > 5
    ):
        raise GazetteWaypointError("Network spans more than five degrees; use a regional extract.")

    lon0 = sum(x for x, _ in all_coords) / len(all_coords)
    lat0 = sum(y for _, y in all_coords) / len(all_coords)
    local = CRS.from_proj4(
        f"+proj=aeqd +lat_0={lat0} +lon_0={lon0} +datum=WGS84 +units=m +no_defs"
    )
    forward = Transformer.from_crs("EPSG:4326", local, always_xy=True).transform
    inverse = Transformer.from_crs(local, "EPSG:4326", always_xy=True).transform
    projected = [(fid, transform(forward, line), props) for fid, line, props in raw_lines]

    results, sequences = [], set()
    for index, anchor in enumerate(anchors):
        if not isinstance(anchor, dict) or anchor.get("approved") is not True:
            raise GazetteWaypointError(f"instruction_anchors[{index}] must be explicitly approved.")
        seq = anchor.get("sequence")
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0 or seq in sequences:
            raise GazetteWaypointError(
                f"instruction_anchors[{index}] needs a unique non-negative sequence."
            )
        sequences.add(seq)
        source_id = anchor.get("source_id")
        if not isinstance(source_id, (str, int)) or not str(source_id).strip():
            raise GazetteWaypointError(f"instruction_anchors[{index}] needs a source_id.")
        xy = anchor.get("coordinates")
        if (
            not isinstance(xy, (list, tuple))
            or len(xy) < 2
            or isinstance(xy[0], bool)
            or isinstance(xy[1], bool)
            or not isinstance(xy[0], (int, float))
            or not isinstance(xy[1], (int, float))
        ):
            raise GazetteWaypointError(
                f"instruction_anchors[{index}] needs [longitude, latitude]."
            )
        lon, lat = float(xy[0]), float(xy[1])
        if (
            not math.isfinite(lon)
            or not math.isfinite(lat)
            or not -180 <= lon <= 180
            or not -90 <= lat <= 90
        ):
            raise GazetteWaypointError(f"instruction_anchors[{index}] is outside WGS84.")
        tolerance = anchor.get("max_snap_distance_m", 50)
        if (
            isinstance(tolerance, bool)
            or not isinstance(tolerance, (int, float))
            or not 0 < tolerance <= 1000
        ):
            raise GazetteWaypointError(
                f"instruction_anchors[{index}] max_snap_distance_m must be in (0, 1000]."
            )

        point = Point(*forward(lon, lat))
        candidates = []
        for fid, line, props in projected:
            measure = float(line.project(point))
            snapped = line.interpolate(measure)
            distance = float(point.distance(snapped))
            if distance <= tolerance:
                candidates.append(
                    {
                        "feature_id": fid,
                        "name": props.get("name"),
                        "snap_coordinates": [round(v, 8) for v in inverse(snapped.x, snapped.y)],
                        "snap_distance_m": round(distance, 2),
                        "measure_m": round(measure, 2),
                        "line_length_m": round(float(line.length), 2),
                        "measure_fraction": round(measure / line.length, 6) if line.length else None,
                    }
                )
        candidates.sort(key=lambda item: (item["snap_distance_m"], item["feature_id"]))
        status = (
            "outside_snap_tolerance"
            if not candidates
            else "ambiguous_road_snap"
            if len(candidates) > 1
            and candidates[1]["snap_distance_m"] - candidates[0]["snap_distance_m"] <= 2
            else "unique_road_snap_needs_review"
        )
        results.append(
            {
                "instruction_sequence": seq,
                "source_id": str(source_id),
                "source_coordinates": [lon, lat],
                "max_snap_distance_m": float(tolerance),
                "status": status,
                "candidates": candidates,
                "route_anchor_approved": False,
            }
        )
    results.sort(key=lambda item: item["instruction_sequence"])
    return {
        "status": "waypoint_snaps_need_review",
        "waypoints": results,
        "limitations": [
            "Only explicitly approved point references are evaluated.",
            "A road snap is a candidate position, not an accepted route anchor.",
            "No path is selected, no connector is fabricated, and no routing provider is called.",
            "Near-equal road snaps remain ambiguous and require analyst review.",
        ],
    }
