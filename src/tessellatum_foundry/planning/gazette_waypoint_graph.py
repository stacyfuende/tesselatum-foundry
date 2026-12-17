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
    adjacency, _, feature_count, edge_count, nodes, diagnostics, _network_feature_ids = _make_graph(network, anchor_map)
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


def reconstruct_instruction_waypoint_segments(
    parsed_route: dict[str, Any], network: dict[str, Any]
) -> dict[str, Any]:
    """Reconstruct between approved waypoints while visiting Gazette road stages in order.

    Each route.instruction_anchors item must include road_instruction_sequence,
    linking the point to a matched road instruction in the selected direction.
    """
    from tessellatum_foundry.planning.gazette_graph import _multi_source_paths, _shortest_paths

    if not isinstance(parsed_route, dict) or not isinstance(parsed_route.get("route"), dict):
        raise ValueError("parsed_route must contain route metadata.")
    directions = parsed_route.get("directions")
    if not isinstance(directions, list) or not directions:
        raise ValueError("parsed_route must contain at least one direction.")
    selected_name = parsed_route["route"].get("direction")
    if selected_name:
        selected = [item for item in directions if item.get("direction") == selected_name]
    elif len(directions) == 1:
        selected = directions
    else:
        raise ValueError("Set route.direction when parsed_route contains multiple directions.")
    if len(selected) != 1:
        raise ValueError("route.direction must identify exactly one parsed direction.")
    direction = selected[0]
    anchors = parsed_route["route"].get("instruction_anchors", [])
    if not isinstance(anchors, list) or len(anchors) < 2:
        raise ValueError("At least two approved instruction_anchors are required.")
    for index, anchor in enumerate(anchors):
        if not isinstance(anchor, dict) or isinstance(anchor.get("road_instruction_sequence"), bool) or not isinstance(anchor.get("road_instruction_sequence"), int):
            raise ValueError(f"instruction_anchors[{index}] needs an integer road_instruction_sequence.")
    snap_result = resolve_waypoint_snaps(parsed_route, network)
    unresolved_snaps = [item for item in snap_result["waypoints"] if item["status"] != "unique_road_snap_needs_review"]
    if unresolved_snaps:
        return {
            "status": "blocked_by_waypoint_snap_review",
            "direction": direction.get("direction"),
            "waypoints": snap_result["waypoints"],
            "segments": [],
            "candidate_geometry": {"type": "FeatureCollection", "features": []},
        }

    road_instructions = [
        item for item in direction.get("instructions", [])
        if item.get("instruction_type") == "road"
    ]
    instruction_by_sequence = {item.get("sequence"): item for item in road_instructions}
    for anchor in anchors:
        instruction = instruction_by_sequence.get(anchor["road_instruction_sequence"])
        if instruction is None:
            raise ValueError(
                f"No road instruction sequence {anchor['road_instruction_sequence']} exists in direction {direction.get('direction')}."
            )

    anchor_map = {
        str(item["instruction_sequence"]): {
            "coordinates": item["source_coordinates"],
            "source_id": item["source_id"],
            "max_snap_distance_m": item["max_snap_distance_m"],
        }
        for item in snap_result["waypoints"]
    }
    adjacency, by_feature, feature_count, edge_count, nodes, diagnostics, _network_feature_ids = _make_graph(network, anchor_map)
    snapped = sorted(snap_result["waypoints"], key=lambda item: item["instruction_sequence"])
    segments, features = [], []
    for start, end in zip(snapped, snapped[1:]):
        start_anchor = next(a for a in anchors if a["sequence"] == start["instruction_sequence"])
        end_anchor = next(a for a in anchors if a["sequence"] == end["instruction_sequence"])
        start_seq = start_anchor["road_instruction_sequence"]
        end_seq = end_anchor["road_instruction_sequence"]
        if start_seq > end_seq:
            segments.append({
                "from_sequence": start["instruction_sequence"],
                "to_sequence": end["instruction_sequence"],
                "status": "gazette_instruction_order_reversed",
                "geometry": None,
                "gaps": [{"from_road_instruction_sequence": start_seq, "to_road_instruction_sequence": end_seq}],
            })
            continue
        stage_instructions = [i for i in road_instructions if start_seq <= i.get("sequence", -1) <= end_seq]
        if not stage_instructions or stage_instructions[0].get("sequence") != start_seq or stage_instructions[-1].get("sequence") != end_seq:
            segments.append({
                "from_sequence": start["instruction_sequence"],
                "to_sequence": end["instruction_sequence"],
                "status": "blocked_by_missing_road_instruction_stage",
                "geometry": None,
                "gaps": [],
            })
            continue
        unresolved = [
            {"instruction_sequence": i.get("sequence"), "resolution_status": i.get("resolution_status")}
            for i in stage_instructions
            if i.get("resolution_status") != "matched"
            or not isinstance(i.get("matches"), list)
            or not i.get("matches")
        ]
        if unresolved:
            segments.append({
                "from_sequence": start["instruction_sequence"],
                "to_sequence": end["instruction_sequence"],
                "status": "blocked_by_unresolved_road_instruction",
                "geometry": None,
                "gaps": unresolved,
            })
            continue
        start_key, end_key = str(start["instruction_sequence"]), str(end["instruction_sequence"])
        if diagnostics[start_key]["status"] != "snapped" or diagnostics[end_key]["status"] != "snapped":
            segments.append({
                "from_sequence": start["instruction_sequence"],
                "to_sequence": end["instruction_sequence"],
                "status": "waypoint_outside_graph_snap_tolerance",
                "geometry": None,
                "gaps": [d for d in (diagnostics[start_key], diagnostics[end_key]) if d["status"] != "snapped"],
            })
            continue
        states = []
        for stage_index, instruction in enumerate(stage_instructions):
            allowed_ids = {str(m["feature_id"]) for m in instruction["matches"]}
            candidates = list({
                edge["edge_id"]: edge
                for feature_id in allowed_ids
                for edge in by_feature.get(feature_id, [])
            }.values())
            if not candidates:
                states = []
                break
            if stage_index == 0:
                distances, paths = _shortest_paths(
                    adjacency, nodes[start_key], allowed_ids, allow_unnamed_connectors=True
                )
                next_states = [
                    {"edge": edge, "cost": distances[edge["start"]] + edge["length_m"],
                     "path": paths[edge["start"]] + (edge,),
                     "anchors": ({"instruction_sequence": instruction.get("sequence"),
                                  "selected_feature_id": edge["source_feature_id"]},)}
                    for edge in candidates if edge["start"] in distances
                ]
            else:
                distances, paths, anchor_paths = _multi_source_paths(
                    adjacency, states, allowed_ids, allow_unnamed_connectors=True
                )
                next_states = [
                    {"edge": edge, "cost": distances[state_key] + edge["length_m"],
                     "path": paths[state_key] + (edge,),
                     "anchors": anchor_paths[state_key] + ({
                         "instruction_sequence": instruction.get("sequence"),
                         "selected_feature_id": edge["source_feature_id"],
                     },)}
                    for edge in candidates
                    for state_key in distances
                    if state_key[0] == edge["start"]
                ]
            states = next_states
            if not states:
                break
        if not states:
            segments.append({
                "from_sequence": start["instruction_sequence"],
                "to_sequence": end["instruction_sequence"],
                "status": "ordered_gazette_road_stages_disconnected",
                "geometry": None,
                "gaps": [{"road_instruction_sequences": [i.get("sequence") for i in stage_instructions]}],
            })
            continue
        final_ids = {str(m["feature_id"]) for m in stage_instructions[-1]["matches"]}
        distances, paths, _ = _multi_source_paths(
            adjacency, states, final_ids, allow_unnamed_connectors=True
        )
        target = nodes[end_key]
        target_states = [key for key in distances if key[0] == target]
        if not target_states:
            segments.append({
                "from_sequence": start["instruction_sequence"],
                "to_sequence": end["instruction_sequence"],
                "status": "final_road_stage_to_waypoint_disconnected",
                "geometry": None,
                "gaps": [{"road_instruction_sequence": end_seq, "to_source_id": end["source_id"]}],
            })
            continue
        target_state = min(target_states, key=lambda key: distances[key])
        path = paths[target_state]
        coordinates = []
        for edge in path:
            for coordinate in edge["coordinates"]:
                if not coordinates or coordinate != coordinates[-1]:
                    coordinates.append(coordinate)
        if len(coordinates) < 2:
            raise ValueError("Constrained waypoint path did not produce a valid line.")
        source_ids = list(dict.fromkeys(edge["source_feature_id"] for edge in path))
        connectors = list(dict.fromkeys(
            edge["source_feature_id"] for edge in path if not edge.get("is_named_feature", False)
        ))
        segment = {
            "from_sequence": start["instruction_sequence"],
            "to_sequence": end["instruction_sequence"],
            "from_source_id": start["source_id"],
            "to_source_id": end["source_id"],
            "from_road_instruction_sequence": start_seq,
            "to_road_instruction_sequence": end_seq,
            "status": "ordered_gazette_waypoint_segment_candidate_needs_review",
            "geometry": {"type": "LineString", "coordinates": coordinates},
            "distance_m": round(distances[target_state], 2),
            "ordered_source_feature_ids": source_ids,
            "connector_source_feature_ids": connectors,
            "ordered_derived_edge_ids": [edge["edge_id"] for edge in path],
            "unverified_direction_feature_ids": list(dict.fromkeys(
                edge["source_feature_id"] for edge in path if not edge["direction_verified"]
            )),
            "road_instruction_sequences": [i["sequence"] for i in stage_instructions],
        }
        segments.append(segment)
        features.append({
            "type": "Feature", "geometry": segment["geometry"],
            "properties": {key: value for key, value in segment.items() if key != "geometry"},
        })
    complete = bool(segments) and all(item["geometry"] is not None for item in segments)
    return {
        "status": "ordered_gazette_waypoint_segments_candidate_needs_review" if complete else "incomplete_ordered_gazette_waypoint_segments",
        "direction": direction.get("direction"),
        "waypoints": snap_result["waypoints"],
        "segments": segments,
        "candidate_geometry": {"type": "FeatureCollection", "features": features},
        "network_diagnostics": {"source_feature_count": feature_count, "noded_source_segment_count": edge_count},
        "geometry_is_operationally_verified": False,
        "limitations": [
            "Every segment is constrained to matched Gazette road instructions between its linked waypoint stages, in Gazette order.",
            "Unrelated named roads are excluded; unnamed network features may connect stages and are reported separately.",
            "Ambiguous or unresolved road matches block that segment.",
            "Unknown one-way metadata is treated as bidirectional and flagged.",
            "No connector is fabricated across disconnected graph components.",
            "This is a candidate corridor, not proof of legal access or actual service operation.",
        ],
    }
