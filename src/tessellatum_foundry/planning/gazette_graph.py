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
from shapely.geometry import LineString, MultiPoint, Point
from shapely.ops import split, transform, unary_union

_GEOD = Geod(ellps="WGS84")


class GazetteGraphError(ValueError):
    """Invalid network or unsupported gazette graph reconstruction input."""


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


def _make_graph(network: dict[str, Any]):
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
            source_lines.append((feature_id, line, direction, direction_known))
            all_coords.extend(coords)

    if not source_lines:
        raise GazetteGraphError("Network contains no LineString or MultiLineString features.")
    lon0 = sum(c[0] for c in all_coords) / len(all_coords)
    lat0 = sum(c[1] for c in all_coords) / len(all_coords)
    if max(c[0] for c in all_coords) - min(c[0] for c in all_coords) > 5 or max(c[1] for c in all_coords) - min(c[1] for c in all_coords) > 5:
        raise GazetteGraphError("Network spans more than five degrees; use a regional extract.")
    local = CRS.from_proj4(f"+proj=aeqd +lat_0={lat0} +lon_0={lon0} +datum=WGS84 +units=m +no_defs")
    forward = Transformer.from_crs("EPSG:4326", local, always_xy=True).transform
    inverse = Transformer.from_crs(local, "EPSG:4326", always_xy=True).transform
    projected = [(fid, transform(forward, line), direction, known) for fid, line, direction, known in source_lines]
    noded = unary_union([item[1] for item in projected])
    geometries = list(noded.geoms) if hasattr(noded, "geoms") else [noded]
    noded_vertices = {
        (float(x), float(y))
        for geom in geometries if isinstance(geom, LineString)
        for x, y in geom.coords
    }

    adjacency = defaultdict(list)
    by_feature = defaultdict(list)
    edge_count = 0
    for feature_id, line, direction, direction_known in projected:
        points = [Point(x, y) for x, y in noded_vertices if line.distance(Point(x, y)) <= 0.01]
        if points:
            pieces = list(split(line, MultiPoint(points)).geoms)
        else:
            pieces = [line]
        for piece_index, piece in enumerate(pieces):
            if not isinstance(piece, LineString) or piece.length <= 0:
                continue
            coords = list(piece.coords)
            coords.sort(key=lambda xy: line.project(Point(xy)))
            for segment_index, (a, b) in enumerate(zip(coords, coords[1:])):
                start, end = tuple(map(float, a)), tuple(map(float, b))
                if start == end:
                    continue
                lonlat = [inverse(*start), inverse(*end)]
                length = abs(_GEOD.inv(*lonlat[0], *lonlat[1])[2])
                base_id = f"{feature_id}:{piece_index}:{segment_index}"
                forward_edge = {
                    "edge_id": base_id, "source_feature_id": feature_id,
                    "start": start, "end": end, "coordinates": lonlat,
                    "length_m": length, "direction_verified": direction_known,
                }
                reverse_edge = {
                    **forward_edge, "edge_id": base_id + ":reverse",
                    "start": end, "end": start, "coordinates": list(reversed(lonlat)),
                }
                if direction in {"forward", "both"}:
                    adjacency[start].append(forward_edge)
                    by_feature[feature_id].append(forward_edge)
                if direction in {"reverse", "both"}:
                    adjacency[end].append(reverse_edge)
                    by_feature[feature_id].append(reverse_edge)
                edge_count += 1
                if edge_count > 20000:
                    raise GazetteGraphError("Noded network exceeds 20000 source segments.")
    return adjacency, by_feature, len(source_lines), edge_count


def _multi_source_paths(adjacency, previous_states):
    """Shortest connector paths seeded by the best paths ending at prior anchors."""
    distances = {}
    paths = {}
    anchor_paths = {}
    queue = []
    for state in previous_states:
        node = state["edge"]["end"]
        cost = state["cost"]
        if cost < distances.get(node, math.inf):
            distances[node] = cost
            paths[node] = state["path"]
            anchor_paths[node] = state["anchors"]
            heapq.heappush(queue, (cost, node))
    while queue:
        cost, node = heapq.heappop(queue)
        if cost > distances.get(node, math.inf):
            continue
        for edge in adjacency.get(node, ()):
            candidate = cost + edge["length_m"]
            target = edge["end"]
            if candidate < distances.get(target, math.inf):
                distances[target] = candidate
                paths[target] = paths[node] + (edge,)
                anchor_paths[target] = anchor_paths[node]
                heapq.heappush(queue, (candidate, target))
    return distances, paths, anchor_paths


def _direction_candidate(direction: dict[str, Any], adjacency, by_feature) -> dict[str, Any]:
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

    states = []
    for layer_index, instruction in enumerate(road_instructions):
        feature_ids = list(dict.fromkeys(str(m["feature_id"]) for m in instruction["matches"]))
        candidates = []
        for feature_id in feature_ids:
            candidates.extend(by_feature.get(feature_id, []))
        # A road match can resolve to a valid line feature that did not create
        # any traversable directed edge (e.g. malformed/degenerate topology).
        unique = {edge["edge_id"]: edge for edge in candidates}
        candidates = list(unique.values())
        if not candidates:
            return {
                "direction": direction.get("direction"),
                "status": "matched_roads_have_no_traversable_edges",
                "geometry": None,
                "gaps": [{"after_instruction_sequence": road_instructions[layer_index - 1].get("sequence") if layer_index else None,
                          "instruction_sequence": instruction.get("sequence"),
                          "source_text": instruction.get("source_text"),
                          "candidate_feature_ids": feature_ids}],
                "unresolved_instructions": [],
            }

        if layer_index == 0:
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
            distances, paths, anchor_paths = _multi_source_paths(adjacency, states)
            next_states = []
            for edge in candidates:
                if edge["start"] in distances:
                    next_states.append({
                        "edge": edge,
                        "cost": distances[edge["start"]] + edge["length_m"],
                        "path": paths[edge["start"]] + (edge,),
                        "anchors": anchor_paths[edge["start"]] + ({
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
    best = min(states, key=lambda state: state["cost"])
    path_edges = best["path"]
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
        "unverified_direction_feature_ids": unknown_direction_edges,
        "gaps": [],
        "unresolved_instructions": [],
        "limitations": [
            "The first and last road-edge positions are not tied to geocoded route terminals.",
            "Landmark and junction instructions are retained in the parsed record but are not geocoded or used as anchors.",
            "A geometric crossing is treated as connected; bridge, tunnel, level, turn, and access restrictions are not evaluated.",
            "Unknown one-way metadata is treated as bidirectional for candidate generation and is flagged as unverified.",
            "Connector paths may traverse other named roads between the selected ordered anchors; inspect the full edge lineage.",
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
    adjacency, by_feature, feature_count, edge_count = _make_graph(network)
    results = [
        _direction_candidate(direction, adjacency, by_feature)
        for direction in parsed_route["directions"]
    ]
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
    return {
        "status": "candidate_needs_review" if features else "no_complete_candidate",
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
        },
        "geometry_is_operationally_verified": False,
    }
