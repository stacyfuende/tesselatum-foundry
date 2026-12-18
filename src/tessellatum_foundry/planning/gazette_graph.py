"""Conservative graph reconstruction for ordered gazette road references.

The output is an analyst-reviewable corridor candidate, not a legally verified
or operational bus route. It deliberately requires exact road-name resolution.
"""
from __future__ import annotations

import heapq
import math
from collections import defaultdict
from typing import Any

from pyproj import CRS, Geod, Transformer
from shapely.geometry import LineString, Point
from shapely.ops import substring, transform, unary_union

_GEOD = Geod(ellps="WGS84")


class GazetteGraphError(ValueError):
    """Invalid network or unsupported gazette graph reconstruction input."""


def _grade_level(properties: dict[str, Any]) -> tuple[int, float | str]:
    """Return a stable vertical-level key from common OSM grade-separation tags."""
    raw_layer = properties.get("layer")
    if raw_layer is not None:
        try:
            layer = float(raw_layer)
        except (TypeError, ValueError):
            return (1, str(raw_layer).strip().casefold())
        if math.isfinite(layer):
            return (0, round(layer, 3))
        return (1, str(raw_layer).strip().casefold())
    bridge = str(properties.get("bridge", "")).strip().casefold() in {"yes", "true", "1"}
    tunnel = str(properties.get("tunnel", "")).strip().casefold() in {"yes", "true", "1"}
    if bridge and tunnel:
        return (1, "bridge+tunnel")
    if bridge:
        return (0, 1.0)
    if tunnel:
        return (0, -1.0)
    return (0, 0.0)


def _node_key(
    x: float, y: float, grade_level: tuple[int, float | str] = (0, 0.0)
) -> tuple[float, float, tuple[int, float | str]]:
    """Canonicalize graph nodes by XY position and vertical level."""
    return round(float(x), 6), round(float(y), 6), grade_level


def _source_id(feature: dict[str, Any], position: int) -> str:
    properties = feature.get("properties") or {}
    value = feature.get("id", properties.get("osm_id", properties.get("id")))
    return str(value) if value is not None and str(value).strip() else f"feature-{position}"


def _oneway(properties: dict[str, Any]) -> tuple[str, bool]:
    value = properties.get("oneway", properties.get("one_way"))
    if isinstance(value, bool):
        return ("forward" if value else "both"), True
    if isinstance(value, (int, float)) and value in (0, 1):
        return ("forward" if value == 1 else "both"), True
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"yes", "true", "1"}:
            return "forward", True
        if normalized in {"-1", "reverse"}:
            return "reverse", True
        if normalized in {"no", "false", "0"}:
            return "both", True
    return "both", False


def _bus_access_status(properties: dict[str, Any]) -> str:
    """Interpret the most specific available OSM-style bus access tag."""
    for key in ("bus", "psv", "motor_vehicle", "vehicle", "access"):
        if key not in properties:
            continue
        value = str(properties[key]).strip().casefold()
        if value in {"no", "private"}:
            return "restricted"
        if value in {"yes", "designated", "permissive"}:
            return "allowed"
        if value in {"destination", "customers", "delivery", "agricultural", "forestry"}:
            return "conditional"
        return "unknown"
    return "unknown"


def _make_graph(network: dict[str, Any], terminal_anchors=None):
    if not isinstance(network, dict) or network.get("type") != "FeatureCollection":
        raise GazetteGraphError("network must be a GeoJSON FeatureCollection.")
    features = network.get("features")
    if not isinstance(features, list) or not features or len(features) > 1000:
        raise GazetteGraphError("network.features must contain 1–1000 features.")

    source_lines = []
    all_coords = []
    seen_ids = set()
    vertex_count = 0
    for position, feature in enumerate(features):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise GazetteGraphError(f"network.features[{position}] must be a Feature.")
        geometry = feature.get("geometry")
        properties = feature.get("properties") or {}
        if not isinstance(geometry, dict) or not isinstance(properties, dict):
            raise GazetteGraphError(f"network.features[{position}] needs geometry and properties objects.")
        if geometry.get("type") not in {"LineString", "MultiLineString"}:
            continue
        feature_id = _source_id(feature, position)
        if feature_id in seen_ids:
            raise GazetteGraphError(f"Duplicate network feature id: {feature_id}.")
        seen_ids.add(feature_id)
        raw = geometry.get("coordinates")
        parts = [raw] if geometry["type"] == "LineString" else raw
        if not isinstance(parts, list) or not parts:
            raise GazetteGraphError(f"network feature {feature_id} has invalid coordinates.")
        direction, direction_known = _oneway(properties)
        is_named_feature = any(
            properties.get(key)
            for key in ("name", "name:en", "official_name", "alt_name", "ref")
        )
        grade_level = _grade_level(properties)
        bus_access = _bus_access_status(properties)
        for part in parts:
            if not isinstance(part, list) or len(part) < 2:
                raise GazetteGraphError(f"network feature {feature_id} needs two or more vertices per part.")
            coords = []
            for coordinate in part:
                if not isinstance(coordinate, (list, tuple)) or len(coordinate) < 2:
                    raise GazetteGraphError(f"network feature {feature_id} has an invalid coordinate.")
                lon, lat = coordinate[0], coordinate[1]
                if isinstance(lon, bool) or isinstance(lat, bool) or not isinstance(lon, (int, float)) or not isinstance(lat, (int, float)):
                    raise GazetteGraphError(f"network feature {feature_id} coordinates must be numeric.")
                lon, lat = float(lon), float(lat)
                if not math.isfinite(lon) or not math.isfinite(lat) or not -180 <= lon <= 180 or not -90 <= lat <= 90:
                    raise GazetteGraphError(f"network feature {feature_id} coordinate is outside WGS84.")
                coords.append((lon, lat))
            line = LineString(coords)
            if line.is_empty or line.length == 0 or not line.is_valid:
                raise GazetteGraphError(f"network feature {feature_id} contains invalid or zero-length linework.")
            vertex_count += len(coords)
            if vertex_count > 5000:
                raise GazetteGraphError("Network exceeds 5000 explicit vertices.")
            source_lines.append((feature_id, line, direction, direction_known, is_named_feature, grade_level, bus_access))
            all_coords.extend(coords)

    if not source_lines:
        raise GazetteGraphError("Network contains no LineString or MultiLineString features.")
    network_feature_ids = {feature_id for feature_id, *_ in source_lines}
    lon0 = sum(c[0] for c in all_coords) / len(all_coords)
    lat0 = sum(c[1] for c in all_coords) / len(all_coords)
    if max(c[0] for c in all_coords) - min(c[0] for c in all_coords) > 5 or max(c[1] for c in all_coords) - min(c[1] for c in all_coords) > 5:
        raise GazetteGraphError("Network spans more than five degrees; use a regional extract.")
    local = CRS.from_proj4(f"+proj=aeqd +lat_0={lat0} +lon_0={lon0} +datum=WGS84 +units=m +no_defs")
    forward = Transformer.from_crs("EPSG:4326", local, always_xy=True).transform
    inverse = Transformer.from_crs(local, "EPSG:4326", always_xy=True).transform
    projected = [
        (fid, transform(forward, line), direction, known, named, grade, bus_access)
        for fid, line, direction, known, named, grade, bus_access in source_lines
    ]
    noded = unary_union([item[1] for item in projected])
    geometries = list(noded.geoms) if hasattr(noded, "geoms") else [noded]
    noded_vertices = {
        (float(x), float(y))
        for geom in geometries if isinstance(geom, LineString)
        for x, y in geom.coords
    }
    anchor_nodes = {}
    anchor_diagnostics = {}
    for anchor_id, anchor in (terminal_anchors or {}).items():
        coordinates = anchor.get("coordinates") if isinstance(anchor, dict) else None
        if (not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2
                or isinstance(coordinates[0], bool) or isinstance(coordinates[1], bool)
                or not isinstance(coordinates[0], (int, float))
                or not isinstance(coordinates[1], (int, float))):
            raise GazetteGraphError(f"Terminal anchor {anchor_id} needs [longitude, latitude] coordinates.")
        lon, lat = float(coordinates[0]), float(coordinates[1])
        if not math.isfinite(lon) or not math.isfinite(lat) or not -180 <= lon <= 180 or not -90 <= lat <= 90:
            raise GazetteGraphError(f"Terminal anchor {anchor_id} is outside WGS84.")
        max_snap = anchor.get("max_snap_distance_m", 100.0)
        if isinstance(max_snap, bool) or not isinstance(max_snap, (int, float)) or not 0 < max_snap <= 1000:
            raise GazetteGraphError(f"Terminal anchor {anchor_id} max_snap_distance_m must be in (0, 1000].")
        point = Point(*forward(lon, lat))
        snap_candidates = [
            (line.distance(point), line, line.interpolate(line.project(point)), grade)
            for _, line, _, _, _, grade, _ in projected
        ]
        snap_distance = min(candidate[0] for candidate in snap_candidates)
        nearest = [
            candidate for candidate in snap_candidates
            if candidate[0] <= snap_distance + 0.01
        ]
        nearest_levels = {candidate[3] for candidate in nearest}
        if len(nearest_levels) > 1:
            anchor_diagnostics[anchor_id] = {
                "source_id": anchor.get("source_id"),
                "snap_distance_m": round(float(snap_distance), 2),
                "max_snap_distance_m": float(max_snap),
                "status": "ambiguous_grade_separation",
            }
            continue
        snap_distance, _, snapped, grade_level = nearest[0]
        anchor_diagnostics[anchor_id] = {
            "source_id": anchor.get("source_id"),
            "snap_distance_m": round(float(snap_distance), 2),
            "max_snap_distance_m": float(max_snap),
            "status": "snapped" if snap_distance <= max_snap else "outside_snap_tolerance",
        }
        if snap_distance <= max_snap:
            anchor_nodes[anchor_id] = _node_key(snapped.x, snapped.y, grade_level)
            noded_vertices.add((float(snapped.x), float(snapped.y)))

    adjacency = defaultdict(list)
    by_feature = defaultdict(list)
    edge_count = 0
    for feature_id, line, direction, direction_known, is_named_feature, grade_level, bus_access in projected:
        cut_measures = [0.0, float(line.length)]
        for x, y in noded_vertices:
            point = Point(x, y)
            if line.distance(point) <= 0.01:
                cut_measures.append(float(line.project(point)))
        ordered_measures = []
        for measure in sorted(cut_measures):
            if not ordered_measures or measure - ordered_measures[-1] > 1e-6:
                ordered_measures.append(measure)
        pieces = [
            substring(line, start, end)
            for start, end in zip(ordered_measures, ordered_measures[1:])
            if end - start > 1e-6
        ]
        for piece_index, piece in enumerate(pieces):
            if not isinstance(piece, LineString) or piece.length <= 0:
                continue
            coords = list(piece.coords)
            coords.sort(key=lambda xy: line.project(Point(xy)))
            for segment_index, (a, b) in enumerate(zip(coords, coords[1:])):
                raw_start, raw_end = tuple(map(float, a)), tuple(map(float, b))
                start = _node_key(*raw_start, grade_level)
                end = _node_key(*raw_end, grade_level)
                if start == end:
                    continue
                lonlat = [inverse(*raw_start), inverse(*raw_end)]
                length = abs(_GEOD.inv(*lonlat[0], *lonlat[1])[2])
                base_id = f"{feature_id}:{piece_index}:{segment_index}"
                forward_edge = {
                    "edge_id": base_id, "source_feature_id": feature_id,
                    "start": start, "end": end, "coordinates": lonlat,
                    "length_m": length, "direction_verified": direction_known,
                    "is_named_feature": is_named_feature,
                    "bus_access_status": bus_access,
                }
                reverse_edge = {
                    **forward_edge, "edge_id": base_id + ":reverse",
                    "start": end, "end": start, "coordinates": list(reversed(lonlat)),
                }
                if direction in {"forward", "both"}:
                    by_feature[feature_id].append(forward_edge)
                    if bus_access != "restricted":
                        adjacency[start].append(forward_edge)
                if direction in {"reverse", "both"}:
                    by_feature[feature_id].append(reverse_edge)
                    if bus_access != "restricted":
                        adjacency[end].append(reverse_edge)
                edge_count += 1
                if edge_count > 20000:
                    raise GazetteGraphError("Noded network exceeds 20000 source segments.")
    return adjacency, by_feature, len(source_lines), edge_count, anchor_nodes, anchor_diagnostics, network_feature_ids


def _shortest_paths(adjacency, start_node, allowed_feature_ids=None, allow_unnamed_connectors=False):
    """Return shortest directed paths restricted to a named stage and unnamed links."""
    distances = {start_node: 0.0}
    paths = {start_node: ()}
    queue = [(0.0, start_node)]
    while queue:
        cost, node = heapq.heappop(queue)
        if cost > distances.get(node, math.inf):
            continue
        for edge in adjacency.get(node, ()):
            if edge.get("bus_access_status") == "restricted":
                continue
            if allowed_feature_ids is not None and (
                edge["source_feature_id"] not in allowed_feature_ids
                and not (allow_unnamed_connectors and not edge.get("is_named_feature", False))
            ):
                continue
            candidate = cost + edge["length_m"]
            target = edge["end"]
            if candidate < distances.get(target, math.inf):
                distances[target] = candidate
                paths[target] = paths[node] + (edge,)
                heapq.heappush(queue, (candidate, target))
    return distances, paths


def _multi_source_paths(adjacency, previous_states, allowed_feature_ids=None, allow_unnamed_connectors=False, turn_restrictions=None, vehicle_profile="bus"):
    """Find shortest paths while retaining incoming-road identity at each node.

    The expanded state is (node, previous source feature), because turn legality
    depends on the road used to enter a junction, not only on the junction itself.
    """
    distances = {}
    paths = {}
    anchor_paths = {}
    queue = []
    serial = 0
    for state in previous_states:
        previous_edge = state["edge"]
        node = previous_edge["end"]
        state_key = (node, previous_edge["source_feature_id"])
        cost = state["cost"]
        if cost < distances.get(state_key, math.inf):
            distances[state_key] = cost
            paths[state_key] = state["path"]
            anchor_paths[state_key] = state["anchors"]
            heapq.heappush(queue, (cost, serial, state_key))
            serial += 1
    while queue:
        cost, _, state_key = heapq.heappop(queue)
        if cost > distances.get(state_key, math.inf):
            continue
        node = state_key[0]
        path = paths[state_key]
        for edge in adjacency.get(node, ()):
            # Do not satisfy a prohibited turn by walking a dead-end connector
            # out and immediately reversing along the same source feature.
            # Continuing along another segment of that feature remains valid.
            previous_edge = path[-1] if path else None
            if (previous_edge is not None
                    and edge["source_feature_id"] == previous_edge["source_feature_id"]
                    and edge["end"] == previous_edge["start"]):
                continue
            if edge.get("bus_access_status") == "restricted":
                continue
            if allowed_feature_ids is not None and (
                edge["source_feature_id"] not in allowed_feature_ids
                and not (allow_unnamed_connectors and not edge.get("is_named_feature", False))
            ):
                continue
            candidate_path = path + (edge,)
            if turn_restrictions and _turn_restriction_violations(candidate_path, turn_restrictions, vehicle_profile):
                continue
            candidate = cost + edge["length_m"]
            target_key = (edge["end"], edge["source_feature_id"])
            if candidate < distances.get(target_key, math.inf):
                distances[target_key] = candidate
                paths[target_key] = candidate_path
                anchor_paths[target_key] = anchor_paths[state_key]
                heapq.heappush(queue, (candidate, serial, target_key))
                serial += 1
    return distances, paths, anchor_paths


def _turn_restriction_violations(path_edges, restrictions, vehicle_profile="bus"):
    """Reject candidate paths that traverse a supplied, sourced turn restriction."""
    if not isinstance(restrictions, list) or len(restrictions) > 500:
        raise GazetteGraphError("network.turn_restrictions must be a list of at most 500 records.")
    supported = {"no_left_turn", "no_right_turn", "no_straight_on", "no_u_turn",
                 "no_entry", "no_exit", "only_straight_on", "only_right_turn",
                 "only_left_turn", "only_u_turn"}
    violations = []
    for index, rule in enumerate(restrictions):
        if not isinstance(rule, dict):
            raise GazetteGraphError(f"Turn restriction {index} must be an object.")
        if any(key not in rule for key in ("from_feature_id", "to_feature_id", "via_coordinates", "restriction")):
            raise GazetteGraphError(f"Turn restriction {index} needs from_feature_id, to_feature_id, via_coordinates and restriction.")
        kind = rule["restriction"]
        if kind not in supported:
            raise GazetteGraphError(f"Turn restriction {index} has unsupported restriction type.")
        via = rule["via_coordinates"]
        if (not isinstance(via, (list, tuple)) or len(via) < 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in via[:2])
                or not -180 <= float(via[0]) <= 180 or not -90 <= float(via[1]) <= 90):
            raise GazetteGraphError(f"Turn restriction {index} via_coordinates must be WGS84 [longitude, latitude].")
        exceptions = rule.get("except", [])
        if not isinstance(exceptions, list) or any(not isinstance(v, str) for v in exceptions):
            raise GazetteGraphError(f"Turn restriction {index} except must be a list.")
        if vehicle_profile in exceptions:
            continue
        from_id, to_id = str(rule["from_feature_id"]), str(rule["to_feature_id"])
        via_point = (float(via[0]), float(via[1]))
        tolerance = rule.get("via_tolerance_m", 20.0)
        if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or not 0 < tolerance <= 100:
            raise GazetteGraphError(f"Turn restriction {index} via_tolerance_m must be in (0, 100].")
        for previous, following in zip(path_edges, path_edges[1:]):
            if previous["source_feature_id"] != from_id:
                continue
            junction = previous["coordinates"][-1]
            if abs(_GEOD.inv(junction[0], junction[1], *via_point)[2]) > tolerance:
                continue
            actual = following["source_feature_id"]
            prohibited = actual == to_id if kind.startswith("no_") else actual != to_id
            if prohibited:
                violations.append({
                    "restriction_id": rule.get("id"), "source_id": rule.get("source_id"),
                    "from_feature_id": from_id, "to_feature_id": to_id,
                    "actual_to_feature_id": actual, "restriction": kind,
                    "via_coordinates": list(via_point),
                })
    return violations


def _paths_from_node(adjacency, start_node, allowed_feature_ids=None, allow_unnamed_connectors=False, turn_restrictions=None, vehicle_profile="bus"):
    """Find directed paths from a source node while preserving incoming-road identity."""
    start_key = (start_node, None)
    distances = {start_key: 0.0}
    paths = {start_key: ()}
    queue = [(0.0, 0, start_key)]
    serial = 1
    while queue:
        cost, _, state_key = heapq.heappop(queue)
        if cost > distances.get(state_key, math.inf):
            continue
        node = state_key[0]
        path = paths[state_key]
        previous_edge = path[-1] if path else None
        for edge in adjacency.get(node, ()):
            if (previous_edge is not None
                    and edge["source_feature_id"] == previous_edge["source_feature_id"]
                    and edge["end"] == previous_edge["start"]):
                continue
            if edge.get("bus_access_status") == "restricted":
                continue
            if allowed_feature_ids is not None and (
                edge["source_feature_id"] not in allowed_feature_ids
                and not (allow_unnamed_connectors and not edge.get("is_named_feature", False))
            ):
                continue
            candidate_path = path + (edge,)
            if turn_restrictions and _turn_restriction_violations(candidate_path, turn_restrictions, vehicle_profile):
                continue
            candidate = cost + edge["length_m"]
            target_key = (edge["end"], edge["source_feature_id"])
            if candidate < distances.get(target_key, math.inf):
                distances[target_key] = candidate
                paths[target_key] = candidate_path
                heapq.heappush(queue, (candidate, serial, target_key))
                serial += 1
    return distances, paths


def _direction_candidate(direction: dict[str, Any], adjacency, by_feature, network_feature_ids, terminal_nodes=None, terminal_diagnostics=None, turn_restrictions=None, instruction_nodes=None, instruction_diagnostics=None) -> dict[str, Any]:
    if not isinstance(direction, dict):
        raise GazetteGraphError("Each parsed direction must be an object.")
    instructions = direction.get("instructions")
    if not isinstance(instructions, list):
        raise GazetteGraphError("Each parsed direction must contain an instructions list.")
    if len(instructions) > 100 or any(not isinstance(item, dict) for item in instructions):
        raise GazetteGraphError("Each direction must contain at most 100 instruction objects.")
    road_instructions = [i for i in instructions if i.get("instruction_type") == "road"]
    if len(road_instructions) > 50:
        raise GazetteGraphError("Each direction may contain at most 50 road instructions.")
    unresolved = [
        {"sequence": i.get("sequence"), "source_text": i.get("source_text"),
         "resolution_status": i.get("resolution_status", "unresolved")}
        for i in road_instructions
        if i.get("resolution_status") not in {"matched", "ambiguous"}
        or not isinstance(i.get("matches"), list)
        or not i.get("matches")
        or any(not isinstance(match, dict) or not isinstance(match.get("feature_id"), (str, int))
               for match in i.get("matches", []))
    ]
    if unresolved:
        return {
            "direction": direction.get("direction"),
            "status": "blocked_by_unresolved_road_instructions",
            "geometry": None,
            "gaps": [],
            "unresolved_instructions": unresolved,
        }
    if not road_instructions:
        return {
            "direction": direction.get("direction"),
            "status": "no_road_anchors",
            "geometry": None,
            "gaps": [],
            "unresolved_instructions": [],
        }
    first_road_sequence = road_instructions[0].get("sequence")
    if any(
        anchor.get("sequence", -1) < first_road_sequence
        for anchor in (instruction_nodes or {}).values()
    ):
        return {
            "direction": direction.get("direction"),
            "status": "intermediate_anchor_precedes_first_road",
            "geometry": None,
            "gaps": [{
                "instruction_sequence": anchor["sequence"],
                "source_id": anchor.get("source_id"),
            } for anchor in (instruction_nodes or {}).values()
            if anchor.get("sequence", -1) < first_road_sequence],
            "unresolved_instructions": [],
        }

    states = []
    for layer_index, instruction in enumerate(road_instructions):
        feature_ids = list(dict.fromkeys(str(m["feature_id"]) for m in instruction["matches"]))
        candidates = []
        for feature_id in feature_ids:
            candidates.extend(by_feature.get(feature_id, []))
        # A road match can resolve to a valid line feature that did not create
        # any traversable directed edge (e.g. malformed/degenerate topology).
        unique = {edge["edge_id"]: edge for edge in candidates}
        all_candidates = list(unique.values())
        restricted_candidates = [
            edge for edge in all_candidates
            if edge.get("bus_access_status") == "restricted"
        ]
        candidates = [
            edge for edge in all_candidates
            if edge.get("bus_access_status") != "restricted"
        ]
        if not candidates:
            return {
                "direction": direction.get("direction"),
                "status": (
                    "matched_roads_restricted_for_bus_access"
                    if restricted_candidates
                    else "matched_roads_have_no_traversable_edges"
                    if any(feature_id in network_feature_ids for feature_id in feature_ids)
                    else "disconnected_road_sequence"
                ),
                "geometry": None,
                "gaps": [{"after_instruction_sequence": road_instructions[layer_index - 1].get("sequence") if layer_index else None,
                          "instruction_sequence": instruction.get("sequence"),
                          "source_text": instruction.get("source_text"),
                          "candidate_feature_ids": feature_ids,
                          "bus_access_restricted_feature_ids": list(dict.fromkeys(
                              edge["source_feature_id"] for edge in restricted_candidates
                          ))}],
                "unresolved_instructions": [],
            }

        if layer_index == 0:
            origin_node = (terminal_nodes or {}).get("origin")
            if origin_node is not None:
                origin_distances, origin_paths = _paths_from_node(
                    adjacency, origin_node, set(feature_ids), allow_unnamed_connectors=True,
                    turn_restrictions=turn_restrictions or []
                )
                states = []
                for edge in candidates:
                    for state_key, distance in origin_distances.items():
                        if state_key[0] != edge["start"]:
                            continue
                        candidate_path = origin_paths[state_key] + (edge,)
                        if turn_restrictions and _turn_restriction_violations(candidate_path, turn_restrictions):
                            continue
                        states.append({
                            "edge": edge,
                            "cost": distance + edge["length_m"],
                            "path": candidate_path,
                            "anchors": ({
                                "instruction_sequence": instruction.get("sequence"),
                                "source_text": instruction.get("source_text"),
                                "candidate_feature_ids": feature_ids,
                                "selected_feature_id": edge["source_feature_id"],
                                "selected_edge_id": edge["edge_id"],
                                "candidate_feature_count": len(feature_ids),
                                "ambiguous_match": len(feature_ids) > 1,
                            },),
                        })
                if not states:
                    return {
                        "direction": direction.get("direction"),
                        "status": "terminal_to_first_road_disconnected",
                        "geometry": None,
                        "gaps": [{
                            "terminal": "origin",
                            "terminal_anchor": (terminal_diagnostics or {}).get("origin"),
                            "instruction_sequence": instruction.get("sequence"),
                            "source_text": instruction.get("source_text"),
                        }],
                        "unresolved_instructions": [],
                    }
            else:
                states = [{
                    "edge": edge, "cost": edge["length_m"], "path": (edge,),
                    "anchors": ({
                        "instruction_sequence": instruction.get("sequence"),
                        "source_text": instruction.get("source_text"),
                        "candidate_feature_ids": feature_ids,
                        "selected_feature_id": edge["source_feature_id"],
                        "selected_edge_id": edge["edge_id"],
                        "candidate_feature_count": len(feature_ids),
                        "ambiguous_match": len(feature_ids) > 1,
                    },),
                } for edge in candidates]
        else:
            distances, paths, anchor_paths = _multi_source_paths(
                adjacency, states, set(feature_ids), allow_unnamed_connectors=True,
                turn_restrictions=turn_restrictions or []
            )
            next_states = []
            rejected_turns = []
            for edge in candidates:
                for state_key, distance in distances.items():
                    if state_key[0] == edge["start"]:
                        candidate_path = paths[state_key] + (edge,)
                        violations = _turn_restriction_violations(candidate_path, turn_restrictions or [])
                        if violations:
                            rejected_turns.extend(violations)
                            continue
                        next_states.append({
                        "edge": edge,
                        "cost": distance + edge["length_m"],
                        "path": paths[state_key] + (edge,),
                        "anchors": anchor_paths[state_key] + ({
                            "instruction_sequence": instruction.get("sequence"),
                            "source_text": instruction.get("source_text"),
                            "candidate_feature_ids": feature_ids,
                            "selected_feature_id": edge["source_feature_id"],
                            "selected_edge_id": edge["edge_id"],
                            "candidate_feature_count": len(feature_ids),
                            "ambiguous_match": len(feature_ids) > 1,
                        },),
                    })
            if not next_states:
                if rejected_turns:
                    return {
                        "direction": direction.get("direction"),
                        "status": "blocked_by_turn_restriction",
                        "geometry": None,
                        "gaps": [],
                        "unresolved_instructions": [],
                        "turn_restriction_violations": rejected_turns,
                        "limitations": [
                            "All reachable transitions into the next Gazette road stage violate supplied turn restrictions.",
                            "No geometry is emitted for a route that cannot satisfy the sourced restrictions.",
                        ],
                    }
                return {
                    "direction": direction.get("direction"),
                    "status": "disconnected_road_sequence",
                    "geometry": None,
                    "gaps": [{
                        "after_instruction_sequence": road_instructions[layer_index - 1].get("sequence"),
                        "instruction_sequence": instruction.get("sequence"),
                        "source_text": instruction.get("source_text"),
                        "candidate_feature_ids": feature_ids,
                    }],
                    "unresolved_instructions": [],
                }
            states = next_states
        next_sequence = (
            road_instructions[layer_index + 1].get("sequence")
            if layer_index + 1 < len(road_instructions) else None
        )
        for anchor in sorted(
            (instruction_nodes or {}).values(), key=lambda item: item["sequence"]
        ):
            anchor_sequence = anchor["sequence"]
            current_sequence = instruction.get("sequence")
            if not isinstance(current_sequence, int) or anchor_sequence <= current_sequence:
                continue
            if next_sequence is not None and anchor_sequence >= next_sequence:
                continue
            anchor_key = anchor["node_key"]
            anchor_diag = (instruction_diagnostics or {}).get(anchor_sequence, {})
            if anchor_diag.get("status") != "snapped":
                return {
                    "direction": direction.get("direction"),
                    "status": "intermediate_anchor_requires_review",
                    "geometry": None,
                    "gaps": [{"instruction_sequence": anchor_sequence, **anchor_diag}],
                    "unresolved_instructions": [],
                }
            distances, paths, anchor_paths = _multi_source_paths(
                adjacency, states, set(feature_ids), allow_unnamed_connectors=True,
                turn_restrictions=turn_restrictions or []
            )
            target_states = [key for key in distances if key[0] == anchor_key]
            if not target_states:
                return {
                    "direction": direction.get("direction"),
                    "status": "intermediate_anchor_disconnected",
                    "geometry": None,
                    "gaps": [{
                        "instruction_sequence": anchor_sequence,
                        "source_id": anchor.get("source_id"),
                        "after_road_instruction_sequence": current_sequence,
                        "before_road_instruction_sequence": next_sequence,
                    }],
                    "unresolved_instructions": [],
                    "turn_restriction_violations": [],
                }
            states = [{
                "edge": paths[key][-1],
                "cost": distances[key],
                "path": paths[key],
                "anchors": anchor_paths[key],
            } for key in target_states if paths[key]]
            if not states:
                return {
                    "direction": direction.get("direction"),
                    "status": "intermediate_anchor_disconnected",
                    "geometry": None,
                    "gaps": [{"instruction_sequence": anchor_sequence, "source_id": anchor.get("source_id")}],
                    "unresolved_instructions": [],
                }
    best = min(states, key=lambda state: state["cost"])
    path_edges = best["path"]
    destination_node = (terminal_nodes or {}).get("destination")
    if destination_node is not None:
        final_feature_ids = {str(match["feature_id"]) for match in road_instructions[-1]["matches"]}
        terminal_distances, terminal_paths, terminal_anchor_paths = _multi_source_paths(
            adjacency, states, final_feature_ids, allow_unnamed_connectors=True,
            turn_restrictions=turn_restrictions or []
        )
        destination_states = [key for key in terminal_distances if key[0] == destination_node]
        if not destination_states:
            return {
                "direction": direction.get("direction"),
                "status": "last_road_to_terminal_disconnected",
                "geometry": None,
                "gaps": [{
                    "terminal": "destination",
                    "terminal_anchor": (terminal_diagnostics or {}).get("destination"),
                    "after_instruction_sequence": road_instructions[-1].get("sequence"),
                }],
                "unresolved_instructions": [],
            }
        destination_state = min(destination_states, key=lambda key: terminal_distances[key])
        path_edges = terminal_paths[destination_state]
        best = {
            **best,
            "path": path_edges,
            "cost": terminal_distances[destination_state],
            "anchors": terminal_anchor_paths[destination_state],
        }
    turn_violations = _turn_restriction_violations(path_edges, turn_restrictions or [])
    if turn_violations:
        return {
            "direction": direction.get("direction"),
            "status": "blocked_by_turn_restriction",
            "geometry": None,
            "gaps": [],
            "unresolved_instructions": [],
            "turn_restriction_violations": turn_violations,
            "limitations": [
                "No compliant path was found through the supplied turn-restriction-aware search.",
                "Turn restrictions are enforced during path expansion; no geometry is emitted when every candidate violates a restriction.",
            ],
        }
    coordinates = []
    for edge in path_edges:
        for coordinate in edge["coordinates"]:
            if not coordinates or coordinate != coordinates[-1]:
                coordinates.append(coordinate)
    if len(coordinates) < 2:
        raise GazetteGraphError("Candidate path did not produce a valid line.")
    source_ids = list(dict.fromkeys(edge["source_feature_id"] for edge in path_edges))
    unknown_direction_edges = list(dict.fromkeys(
        edge["source_feature_id"] for edge in path_edges if not edge["direction_verified"]
    ))
    return {
        "direction": direction.get("direction"),
        "source_text": direction.get("source_text"),
        "status": "connected_road_sequence_candidate_needs_review",
        "geometry": {"type": "LineString", "coordinates": coordinates},
        "distance_m": round(best["cost"], 2),
        "ordered_source_feature_ids": source_ids,
        "ordered_derived_edge_ids": [edge["edge_id"] for edge in path_edges],
        "selected_road_anchors": list(best["anchors"]),
        "terminal_anchors": {
            "used": bool(terminal_nodes),
            "origin": (terminal_diagnostics or {}).get("origin"),
            "destination": (terminal_diagnostics or {}).get("destination"),
        },
        "intermediate_place_anchors": [
            {
                "instruction_sequence": item["sequence"],
                "source_id": item.get("source_id"),
                "snap_diagnostic": (instruction_diagnostics or {}).get(item["sequence"]),
            }
            for item in sorted((instruction_nodes or {}).values(), key=lambda value: value["sequence"])
        ],
        "unverified_direction_feature_ids": unknown_direction_edges,
        "unverified_bus_access_feature_ids": list(dict.fromkeys(
            edge["source_feature_id"] for edge in path_edges
            if edge.get("bus_access_status") != "allowed"
        )),
        "connector_source_feature_ids": list(dict.fromkeys(
            edge["source_feature_id"] for edge in path_edges
            if not edge.get("is_named_feature", False)
        )),
        "gaps": [],
        "unresolved_instructions": [],
        "limitations": [
            "Terminal coordinates are used only when explicitly supplied as route.origin_anchor and route.destination_anchor; otherwise the candidate starts and ends at selected road-edge anchors.",
            "Approved intermediate landmark and junction anchors are visited in Gazette instruction order and constrained to the preceding road stage plus unnamed connectors.",
            "Graph nodes use explicit layer, bridge, and tunnel tags to separate different vertical levels; missing or inconsistent source tags can still create false connections and require review.",
            "Sourced turn restrictions are enforced during path expansion; the incoming source-road identity is retained at junctions.",
            "Unknown one-way metadata is treated as bidirectional for candidate generation and is flagged as unverified.",
            "Traversal is constrained to the current Gazette-named road stage plus unnamed network features as explicit connectors; unrelated named roads are excluded.",
            "Unnamed connector features are source-network geometry, not Gazette instructions; their suitability requires analyst review.",
            "Input coordinates are assumed to be WGS84 longitude/latitude; no CRS transformation is inferred.",
            "This is a candidate corridor, not proof of legal bus access or current service operation.",
        ],
    }


def reconstruct_gazette_route(
    parsed_route: dict[str, Any],
    network: dict[str, Any],
) -> dict[str, Any]:
    """Build connected candidate geometry through matched road instructions.

    Only exact road-name matches already attached by resolve_road_names are
    accepted. Outbound and return are reconstructed independently. Missing
    matches or graph gaps return no complete geometry rather than a fake link.
    """
    if (
        not isinstance(parsed_route, dict)
        or not isinstance(parsed_route.get("directions"), list)
        or not isinstance(parsed_route.get("route"), dict)
        or not isinstance(parsed_route.get("source", {}), dict)
    ):
        raise GazetteGraphError("parsed_route must contain source, route metadata and directions.")
    route_metadata = parsed_route["route"]
    origin_anchor = route_metadata.get("origin_anchor")
    destination_anchor = route_metadata.get("destination_anchor")
    supplied_anchors = {"origin": origin_anchor, "destination": destination_anchor}
    if any(value is not None for value in supplied_anchors.values()) and not all(
        isinstance(value, dict) for value in supplied_anchors.values()
    ):
        raise GazetteGraphError("Supply both route.origin_anchor and route.destination_anchor, or neither.")
    anchor_input = supplied_anchors if all(isinstance(value, dict) for value in supplied_anchors.values()) else {}
    for direction in parsed_route["directions"]:
        if not isinstance(direction, dict):
            raise GazetteGraphError("Each parsed direction must be an object.")
        direction_label = direction.get("direction")
        if not isinstance(direction_label, str) or not direction_label.strip():
            raise GazetteGraphError("Each parsed direction needs a non-empty direction label.")
        direction_anchors = direction.get("instruction_anchors", [])
        if not isinstance(direction_anchors, list):
            raise GazetteGraphError("direction.instruction_anchors must be a list.")
        seen_instruction_anchor_sequences = set()
        direction_instructions = {
            item.get("sequence"): item for item in direction.get("instructions", [])
            if isinstance(item, dict)
        }
        for anchor in direction_anchors:
            if not isinstance(anchor, dict) or isinstance(anchor.get("sequence"), bool) or not isinstance(anchor.get("sequence"), int):
                raise GazetteGraphError("Each approved instruction anchor needs an integer sequence.")
            sequence = anchor["sequence"]
            instruction = direction_instructions.get(sequence)
            if instruction is None or instruction.get("instruction_type") not in {"terminal", "junction", "landmark"}:
                raise GazetteGraphError(f"Instruction anchor sequence {sequence} does not identify a place instruction in this direction.")
            if sequence in seen_instruction_anchor_sequences:
                raise GazetteGraphError(f"Duplicate instruction anchor sequence: {sequence}.")
            seen_instruction_anchor_sequences.add(sequence)
            if not isinstance(anchor.get("source_id"), str) or not anchor["source_id"].strip():
                raise GazetteGraphError(f"Instruction anchor sequence {sequence} needs a source_id.")
            key = f"instruction:{direction.get('direction')}:{sequence}"
            if key in anchor_input:
                raise GazetteGraphError(f"Duplicate instruction anchor sequence: {anchor['sequence']}.")
            anchor_input[key] = {
                "coordinates": anchor.get("coordinates"),
                "source_id": anchor.get("source_id"),
                "max_snap_distance_m": anchor.get("max_snap_distance_m", 50.0),
            }
    adjacency, by_feature, feature_count, edge_count, anchor_nodes, anchor_diagnostics, network_feature_ids = _make_graph(
        network, anchor_input
    )
    results = []
    for direction in parsed_route["directions"]:
        instruction_nodes = {}
        instruction_diagnostics = {}
        for anchor in direction.get("instruction_anchors", []):
            key = f"instruction:{direction.get('direction')}:{anchor['sequence']}"
            instruction_nodes[anchor["sequence"]] = {
                **anchor,
                "node_key": anchor_nodes.get(key),
            }
            instruction_diagnostics[anchor["sequence"]] = anchor_diagnostics[key]
        direction_nodes = {}
        direction_diagnostics = {}
        if all(isinstance(value, dict) for value in supplied_anchors.values()):
            if any(anchor_diagnostics[key]["status"] != "snapped" for key in ("origin", "destination")):
                results.append({
                    "direction": direction.get("direction"),
                    "status": (
                        "terminal_anchor_requires_review"
                        if any(anchor_diagnostics[key]["status"] == "ambiguous_grade_separation"
                               for key in ("origin", "destination"))
                        else "terminal_anchor_outside_snap_tolerance"
                    ),
                    "geometry": None,
                    "gaps": [{"terminal": key, **anchor_diagnostics[key]}
                             for key in ("origin", "destination")
                             if anchor_diagnostics[key]["status"] != "snapped"],
                    "unresolved_instructions": [],
                })
                continue
            reverse = direction.get("direction") == "return"
            first, last = ("destination", "origin") if reverse else ("origin", "destination")
            direction_nodes = {"origin": anchor_nodes[first], "destination": anchor_nodes[last]}
            direction_diagnostics = {
                "origin": anchor_diagnostics[first],
                "destination": anchor_diagnostics[last],
            }
        results.append(_direction_candidate(
            direction, adjacency, by_feature, network_feature_ids,
            direction_nodes, direction_diagnostics,
            network.get("turn_restrictions", []), instruction_nodes, instruction_diagnostics
        ))
    features = []
    for result in results:
        if result.get("geometry"):
            features.append({
                "type": "Feature",
                "geometry": result["geometry"],
                "properties": {
                    "route_id": parsed_route["route"].get("route_id"),
                    "direction": result.get("direction"),
                    "gazette_publication": parsed_route.get("source", {}).get("publication"),
                    "gazette_notice_number": parsed_route.get("source", {}).get("notice_number"),
                    "gazette_publication_date": parsed_route.get("source", {}).get("publication_date"),
                    "status": result["status"],
                    "source_feature_ids": result.get("ordered_source_feature_ids", []),
                    "derived_edge_ids": result.get("ordered_derived_edge_ids", []),
                    "distance_m": result.get("distance_m"),
                },
            })
    successful_direction_count = sum(
        result.get("geometry") is not None for result in results
    )
    if successful_direction_count == 0:
        route_status = "no_complete_candidate"
    elif successful_direction_count < len(results):
        route_status = "partial_candidate_needs_review"
    else:
        route_status = "candidate_needs_review"
    return {
        "status": route_status,
        "route_id": parsed_route["route"].get("route_id"),
        "route": parsed_route["route"],
        "source": parsed_route.get("source", {}),
        "network_metadata": network.get("metadata", {}),
        "directions": results,
        "candidate_geometry": {
            "type": "FeatureCollection",
            "features": features,
        },
        "network_diagnostics": {
            "source_feature_count": feature_count,
            "noded_source_segment_count": edge_count,
            "grade_separation_model": "layer/bridge/tunnel-aware graph nodes",
            "bus_access_restricted_feature_ids": sorted({
                edge["source_feature_id"]
                for edges in by_feature.values() for edge in edges
                if edge.get("bus_access_status") == "restricted"
            }),
            "bus_access_unverified_feature_ids": sorted({
                edge["source_feature_id"]
                for edges in by_feature.values() for edge in edges
                if edge.get("bus_access_status") != "allowed"
            }),
        },
        "geometry_is_operationally_verified": False,
    }
