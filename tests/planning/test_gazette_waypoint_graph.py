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
