from __future__ import annotations

import pytest

from tessellatum_foundry.planning.network_import import NetworkImportError, prepare_stop_graph


def fixtures():
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "road-1",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.8, -1.3], [36.81, -1.3], [36.82, -1.3]],
                },
                "properties": {},
            },
            {
                "type": "Feature",
                "id": "road-2",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.82, -1.3], [36.83, -1.3]],
                },
                "properties": {"one_way": True},
            },
        ],
    }
    stops = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "A",
                "geometry": {"type": "Point", "coordinates": [36.8001, -1.3]},
                "properties": {"name": "Origin"},
            },
            {
                "type": "Feature",
                "id": "B",
                "geometry": {"type": "Point", "coordinates": [36.82, -1.3]},
                "properties": {"name": "Central"},
            },
            {
                "type": "Feature",
                "id": "C",
                "geometry": {"type": "Point", "coordinates": [36.83, -1.3]},
                "properties": {"name": "Destination"},
            },
        ],
    }
    return network, stops


def test_prepares_directed_stop_graph_from_explicit_line_vertices():
    network, stops = fixtures()
    result = prepare_stop_graph(network, stops, snap_tolerance_m=100)
    assert result["status"] == "prepared"
    assert [item["stop_id"] for item in result["stops"]] == ["A", "B", "C"]
    assert result["diagnostics"]["snapped_stop_count"] == 3
    assert result["diagnostics"]["reachable_directed_link_count"] == 4
    links = {(item["from_stop_id"], item["to_stop_id"]): item for item in result["links"]}
    assert links[("A", "B")]["cost_m"] > 0
    assert ("A", "C") in links
    assert ("C", "A") not in links
    assert all(item["one_way"] is True for item in result["links"])
    assert links[("A", "B")]["source_feature_ids"] == ["road-1"]
    assert links[("A", "C")]["source_feature_ids"] == ["road-1", "road-2"]


def test_rejects_stops_outside_snap_tolerance():
    network, stops = fixtures()
    stops["features"][0]["geometry"]["coordinates"] = [36.9, -1.3]
    with pytest.raises(NetworkImportError, match="beyond snap tolerance"):
        prepare_stop_graph(network, stops, snap_tolerance_m=50)


def test_nodes_geometric_crossings_and_connects_crossing_linework():
    network, stops = fixtures()
    network["features"] = [
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.82, -1.28]]},
            "properties": {},
        },
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.28], [36.82, -1.3]]},
            "properties": {},
        },
    ]
    stops["features"] = [
        {"type": "Feature", "id": "A", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {}},
        {"type": "Feature", "id": "B", "geometry": {"type": "Point", "coordinates": [36.82, -1.3]}, "properties": {}},
    ]
    result = prepare_stop_graph(network, stops, snap_tolerance_m=100)
    assert len(result["links"]) == 2
    assert result["diagnostics"]["unreachable_stop_pairs"] == 0
    assert result["diagnostics"]["noded_vertex_count"] == 5


def test_rejects_invalid_line_direction_metadata():
    network, stops = fixtures()
    network["features"][0]["properties"]["one_way"] = "yes"
    with pytest.raises(NetworkImportError, match="one_way must be boolean"):
        prepare_stop_graph(network, stops)


def test_rejects_duplicate_stop_ids():
    network, stops = fixtures()
    stops["features"][1]["id"] = "A"
    with pytest.raises(NetworkImportError, match="Duplicate stop id"):
        prepare_stop_graph(network, stops)


def test_rejects_invalid_or_oversized_geometry():
    network, stops = fixtures()
    network["features"][0]["geometry"]["coordinates"][0] = [float("nan"), -1.3]
    with pytest.raises(NetworkImportError, match="finite"):
        prepare_stop_graph(network, stops)
    network, stops = fixtures()
    network["features"][0]["geometry"]["coordinates"] = [[0, 0]] * 5001
    with pytest.raises(NetworkImportError, match="5000 explicit vertices"):
        prepare_stop_graph(network, stops)


def test_snaps_stop_to_segment_interior_and_splits_the_graph():
    network, _ = fixtures()
    stops = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "A", "geometry": {"type": "Point", "coordinates": [36.805, -1.2999]}, "properties": {}},
            {"type": "Feature", "id": "B", "geometry": {"type": "Point", "coordinates": [36.82, -1.3]}, "properties": {}},
        ],
    }
    result = prepare_stop_graph(network, stops, snap_tolerance_m=50)
    assert result["diagnostics"]["snapped_stop_count"] == 2
    assert result["stops"][0]["snapped_coordinate"][0] == pytest.approx(36.805, abs=1e-5)
    assert result["stops"][0]["snap_distance_m"] < 20
    assert len(result["links"]) == 2


def test_rejects_networks_too_large_for_local_projection():
    network, stops = fixtures()
    network["features"][0]["geometry"]["coordinates"] = [[0, 0], [6, 0]]
    with pytest.raises(NetworkImportError, match="more than 5 degrees"):
        prepare_stop_graph(network, stops)
