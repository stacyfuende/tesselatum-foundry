from __future__ import annotations

import pytest

from tessellatum_foundry.planning.gazette_waypoints import (
    GazetteWaypointError,
    resolve_waypoint_snaps,
)


def _network():
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "road-main",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.8, -1.3], [36.9, -1.3]],
                },
                "properties": {"name": "Main Road"},
            }
        ],
    }


def _parsed(coordinates=(36.85, -1.3002), tolerance=50):
    return {
        "route": {
            "instruction_anchors": [
                {
                    "sequence": 2,
                    "source_id": "gazetteer-junction-7",
                    "coordinates": list(coordinates),
                    "approved": True,
                    "max_snap_distance_m": tolerance,
                }
            ]
        }
    }


def test_waypoint_snap_reports_position_along_long_road_with_lineage():
    result = resolve_waypoint_snaps(_parsed(), _network())
    waypoint = result["waypoints"][0]
    candidate = waypoint["candidates"][0]
    assert waypoint["status"] == "unique_road_snap_needs_review"
    assert waypoint["source_id"] == "gazetteer-junction-7"
    assert candidate["feature_id"] == "road-main"
    assert 0.45 < candidate["measure_fraction"] < 0.55
    assert candidate["snap_distance_m"] > 0
    assert waypoint["route_anchor_approved"] is False


def test_waypoint_outside_tolerance_is_not_snapped():
    result = resolve_waypoint_snaps(_parsed((36.85, -1.29), 20), _network())
    assert result["waypoints"][0]["status"] == "outside_snap_tolerance"
    assert result["waypoints"][0]["candidates"] == []


def test_waypoint_requires_explicit_analyst_approval():
    parsed = _parsed()
    parsed["route"]["instruction_anchors"][0]["approved"] = False
    with pytest.raises(GazetteWaypointError, match="explicitly approved"):
        resolve_waypoint_snaps(parsed, _network())


def test_waypoint_requires_source_lineage():
    parsed = _parsed()
    parsed["route"]["instruction_anchors"][0]["source_id"] = ""
    with pytest.raises(GazetteWaypointError, match="source_id"):
        resolve_waypoint_snaps(parsed, _network())


def test_near_equal_road_snaps_remain_ambiguous():
    network = _network()
    network["features"].append(
        {
            "type": "Feature",
            "id": "road-parallel",
            "geometry": {
                "type": "LineString",
                "coordinates": [[36.8, -1.30001], [36.9, -1.30001]],
            },
            "properties": {"name": "Parallel Road"},
        }
    )
    result = resolve_waypoint_snaps(_parsed(), network)
    assert result["waypoints"][0]["status"] == "ambiguous_road_snap"
    assert len(result["waypoints"][0]["candidates"]) == 2
