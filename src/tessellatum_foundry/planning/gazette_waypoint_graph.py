"""Directed graph segments between explicitly reviewed Gazette waypoints."""
from __future__ import annotations
from typing import Any
from tessellatum_foundry.planning.gazette_graph import _make_graph, _shortest_paths
from tessellatum_foundry.planning.gazette_waypoints import resolve_waypoint_snaps

def reconstruct_waypoint_segments(parsed_route: dict[str, Any], network: dict[str, Any]) -> dict[str, Any]:
    """Build directed candidate segments between sequential approved waypoint anchors.

    This is a waypoint-constrained graph operation. It does not yet enforce the
    Gazette's named-road instruction sequence; every segment is flagged for review.
    """
    if not isinstance(parsed_route, dict) or not isinstance(parsed_route.get("route"), dict):
        raise ValueError("parsed_route must contain route metadata.")
    anchors = parsed_route["route"].get("instruction_anchors", [])
    if not isinstance(anchors, list) or len(anchors) < 2:
        raise ValueError("At least two approved instruction_anchors are required.")
    snap_result = resolve_waypoint_snaps(parsed_route, network)
    unresolved = [item for item in snap_result["waypoints"]
                  if item["status"] != "unique_road_snap_needs_review"]
    if unresolved:
        return {
            "status": "blocked_by_waypoint_snap_review",
            "waypoints": snap_result["waypoints"],
            "segments": [],
            "candidate_geometry": {"type": "FeatureCollection", "features": []},
        }
    anchor_map = {
        str(item["instruction_sequence"]): {
            "coordinates": item["source_coordinates"],
            "source_id": item["source_id"],
            "max_snap_distance_m": item["max_snap_distance_m"],
        }
        for item in snap_result["waypoints"]
    }
    adjacency, _, feature_count, edge_count, nodes, diagnostics = _make_graph(network, anchor_map)
    ordered = sorted(snap_result["waypoints"], key=lambda item: item["instruction_sequence"])
    segments, features = [], []
    for start, end in zip(ordered, ordered[1:]):
        start_key, end_key = str(start["instruction_sequence"]), str(end["instruction_sequence"])
        start_diag, end_diag = diagnostics[start_key], diagnostics[end_key]
        if start_diag["status"] != "snapped" or end_diag["status"] != "snapped":
            segments.append({
                "from_sequence": start["instruction_sequence"],
                "to_sequence": end["instruction_sequence"],
                "status": "waypoint_outside_graph_snap_tolerance",
                "geometry": None,
                "gaps": [d for d in (start_diag, end_diag) if d["status"] != "snapped"],
            })
            continue
        distances, paths = _shortest_paths(adjacency, nodes[start_key])
        if nodes[end_key] not in distances:
            segments.append({
                "from_sequence": start["instruction_sequence"],
                "to_sequence": end["instruction_sequence"],
                "status": "directed_waypoint_segment_disconnected",
                "geometry": None,
                "gaps": [{"from_source_id": start["source_id"], "to_source_id": end["source_id"]}],
            })
            continue
        path = paths[nodes[end_key]]
        coords = []
        for edge in path:
            for coord in edge["coordinates"]:
                if not coords or coord != coords[-1]:
                    coords.append(coord)
        if len(coords) < 2:
            segments.append({
                "from_sequence": start["instruction_sequence"],
                "to_sequence": end["instruction_sequence"],
                "status": "empty_waypoint_segment",
                "geometry": None,
                "gaps": [],
            })
            continue
        source_ids = list(dict.fromkeys(edge["source_feature_id"] for edge in path))
        segment = {
            "from_sequence": start["instruction_sequence"],
            "to_sequence": end["instruction_sequence"],
            "from_source_id": start["source_id"],
            "to_source_id": end["source_id"],
            "status": "directed_waypoint_segment_candidate_needs_review",
            "geometry": {"type": "LineString", "coordinates": coords},
            "distance_m": round(distances[nodes[end_key]], 2),
            "ordered_source_feature_ids": source_ids,
            "ordered_derived_edge_ids": [edge["edge_id"] for edge in path],
            "unverified_direction_feature_ids": list(dict.fromkeys(
                edge["source_feature_id"] for edge in path if not edge["direction_verified"]
            )),
        }
        segments.append(segment)
        features.append({
            "type": "Feature", "geometry": segment["geometry"],
            "properties": {
                "from_sequence": segment["from_sequence"], "to_sequence": segment["to_sequence"],
                "from_source_id": start["source_id"], "to_source_id": end["source_id"],
                "status": segment["status"], "source_feature_ids": source_ids,
                "derived_edge_ids": segment["ordered_derived_edge_ids"],
                "distance_m": segment["distance_m"],
            },
        })
    complete = len(segments) > 0 and all(s["geometry"] is not None for s in segments)
    return {
        "status": "waypoint_segments_candidate_needs_review" if complete else "incomplete_waypoint_segments",
        "waypoints": snap_result["waypoints"],
        "segments": segments,
        "candidate_geometry": {"type": "FeatureCollection", "features": features},
        "network_diagnostics": {"source_feature_count": feature_count, "noded_source_segment_count": edge_count},
        "geometry_is_operationally_verified": False,
        "limitations": [
            "Segments connect sequential approved waypoint anchors using directed shortest paths.",
            "The Gazette's named-road instruction sequence is not yet enforced between waypoints.",
            "Intermediate connectors may traverse unnamed or differently named road features; inspect lineage.",
            "Unknown one-way metadata is treated as bidirectional and flagged.",
            "No connector is fabricated across disconnected graph components.",
            "This is a candidate corridor, not proof of legal access or actual service operation.",
        ],
    }
