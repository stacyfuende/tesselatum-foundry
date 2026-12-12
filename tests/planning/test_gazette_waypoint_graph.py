from __future__ import annotations

from tessellatum_foundry.planning.gazette_waypoint_graph import (
    reconstruct_waypoint_segments,
)


def _network(oneway=None):
    props = {"name": "Long Road"}
    if oneway is not None:
        props["oneway"] = oneway
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "road-long",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.8, -1.3], [36.9, -1.3]],
                },
                "properties": props,
            }
        ],
    }


def _parsed(points=((36.82, -1.30001), (36.88, -1.30001))):
    return {
        "route": {
            "instruction_anchors": [
                {
                    "sequence": index,
                    "source_id": f"gazette-point-{index}",
                    "coordinates": list(xy),
                    "approved": True,
                    "max_snap_distance_m": 20,
                }
                for index, xy in enumerate(points)
            ]
        }
    }


def test_builds_directed_segment_between_two_positions_on_same_long_road():
    result = reconstruct_waypoint_segments(_parsed(), _network())
    segment = result["segments"][0]
    assert result["status"] == "waypoint_segments_candidate_needs_review"
    assert segment["status"] == "directed_waypoint_segment_candidate_needs_review"
    assert segment["from_source_id"] == "gazette-point-0"
    assert segment["to_source_id"] == "gazette-point-1"
    assert segment["ordered_source_feature_ids"] == ["road-long"]
    assert segment["distance_m"] > 6000
    assert len(result["candidate_geometry"]["features"]) == 1
    assert result["geometry_is_operationally_verified"] is False


def test_reverse_traversal_on_one_way_road_is_disconnected():
    points = ((36.88, -1.30001), (36.82, -1.30001))
    result = reconstruct_waypoint_segments(_parsed(points), _network("yes"))
    assert result["status"] == "incomplete_waypoint_segments"
    assert result["segments"][0]["status"] == "directed_waypoint_segment_disconnected"
    assert result["segments"][0]["geometry"] is None


def test_ambiguous_waypoint_snap_blocks_segment_creation():
    network = _network()
    network["features"].append(
        {
            "type": "Feature",
            "id": "parallel",
            "geometry": {
                "type": "LineString",
                "coordinates": [[36.8, -1.30001], [36.9, -1.30001]],
            },
            "properties": {"name": "Parallel"},
        }
    )
    result = reconstruct_waypoint_segments(_parsed(), network)
    assert result["status"] == "blocked_by_waypoint_snap_review"
    assert result["segments"] == []


def _ordered_network():
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "road-a",
             "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
             "properties": {"name": "Alpha Road"}},
            {"type": "Feature", "id": "connector",
             "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
             "properties": {}},
            {"type": "Feature", "id": "road-b",
             "geometry": {"type": "LineString", "coordinates": [[36.82, -1.3], [36.83, -1.3]]},
             "properties": {"name": "Beta Road"}},
        ],
    }


def _ordered_parsed(start_stage=0, end_stage=1):
    return {
        "route": {
            "direction": "outbound",
            "instruction_anchors": [
                {"sequence": 0, "source_id": "gazette-junction-a",
                 "coordinates": [36.805, -1.30001], "approved": True,
                 "max_snap_distance_m": 20, "road_instruction_sequence": start_stage},
                {"sequence": 1, "source_id": "gazette-junction-b",
                 "coordinates": [36.825, -1.30001], "approved": True,
                 "max_snap_distance_m": 20, "road_instruction_sequence": end_stage},
            ],
        },
        "directions": [{
            "direction": "outbound",
            "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ],
        }],
    }


def test_waypoint_segments_enforce_ordered_gazette_road_stages():
    from tessellatum_foundry.planning.gazette_waypoint_graph import (
        reconstruct_instruction_waypoint_segments,
    )

    result = reconstruct_instruction_waypoint_segments(_ordered_parsed(), _ordered_network())
    segment = result["segments"][0]
    assert result["status"] == "ordered_gazette_waypoint_segments_candidate_needs_review"
    assert segment["road_instruction_sequences"] == [0, 1]
    assert segment["ordered_source_feature_ids"] == ["road-a", "connector", "road-b"]
    assert segment["connector_source_feature_ids"] == ["connector"]
    assert segment["from_source_id"] == "gazette-junction-a"
    assert segment["to_source_id"] == "gazette-junction-b"


def test_waypoint_segments_cannot_use_unrelated_named_shortcut():
    from tessellatum_foundry.planning.gazette_waypoint_graph import (
        reconstruct_instruction_waypoint_segments,
    )

    network = _ordered_network()
    network["features"].append({
        "type": "Feature", "id": "shortcut",
        "geometry": {"type": "LineString", "coordinates": [[36.805, -1.3], [36.825, -1.3]]},
        "properties": {"name": "Unlisted Shortcut Road"},
    })
    result = reconstruct_instruction_waypoint_segments(_ordered_parsed(), network)
    segment = result["segments"][0]
    assert segment["geometry"] is not None
    assert "shortcut" not in segment["ordered_source_feature_ids"]


def test_waypoint_segments_reject_reversed_gazette_instruction_order():
    from tessellatum_foundry.planning.gazette_waypoint_graph import (
        reconstruct_instruction_waypoint_segments,
    )

    result = reconstruct_instruction_waypoint_segments(
        _ordered_parsed(start_stage=1, end_stage=0), _ordered_network()
    )
    assert result["segments"][0]["status"] == "gazette_instruction_order_reversed"
    assert result["segments"][0]["geometry"] is None


def test_waypoint_segments_block_ambiguous_road_instruction():
    from tessellatum_foundry.planning.gazette_waypoint_graph import (
        reconstruct_instruction_waypoint_segments,
    )

    parsed = _ordered_parsed()
    parsed["directions"][0]["instructions"][1]["resolution_status"] = "ambiguous"
    parsed["directions"][0]["instructions"][1]["matches"].append({"feature_id": "other"})
    result = reconstruct_instruction_waypoint_segments(parsed, _ordered_network())
    assert result["segments"][0]["status"] == "blocked_by_unresolved_road_instruction"
    assert result["segments"][0]["geometry"] is None
