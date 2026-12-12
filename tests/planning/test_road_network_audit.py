from __future__ import annotations

from copy import deepcopy

from tessellatum_foundry.planning.road_network_audit import audit_road_network_source


def test_audit_reports_provenance_direction_and_endpoint_topology_without_rewriting_source():
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "way/10",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {
                    "name": "Alpha Road",
                    "oneway": "-1",
                    "bus": "yes",
                    "bridge": "yes",
                },
            },
            {
                "type": "Feature",
                "id": "way/11",
                "geometry": {
                    "type": "MultiLineString",
                    "coordinates": [[[36.81, -1.3], [36.82, -1.3]]],
                },
                "properties": {"official_name": "Beta Road", "access": "yes"},
            },
        ],
    }
    original = deepcopy(network)

    result = audit_road_network_source(network)

    assert result["status"] == "ready_for_review"
    assert result["source_feature_count"] == 2
    assert result["vertex_count"] == 4
    assert result["stable_source_id_count"] == 2
    assert result["direction_value_counts"] == {"reverse": 1, "unknown": 1}
    assert result["tag_coverage_counts"]["name"] == 1
    assert result["tag_coverage_counts"]["official_name"] == 1
    assert result["coordinate_bounds_wgs84"] == {
        "west": 36.8, "south": -1.3, "east": 36.82, "north": -1.3
    }
    assert result["endpoint_topology"]["valid_line_part_count"] == 2
    assert result["endpoint_topology"]["unique_endpoint_count"] == 3
    assert result["endpoint_topology"]["degree_one_endpoint_count"] == 2
    assert result["endpoint_topology"]["exact_coordinate_component_count"] == 1
    assert any(item["code"] == "direction_unknown" for item in result["warnings"])
    assert network == original


def test_endpoint_topology_does_not_snap_near_coincident_endpoints():
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "way/1",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {},
            },
            {
                "type": "Feature",
                "id": "way/2",
                "geometry": {"type": "LineString", "coordinates": [[36.8100001, -1.3], [36.82, -1.3]]},
                "properties": {},
            },
        ],
    }

    result = audit_road_network_source(network)

    topology = result["endpoint_topology"]
    assert topology["exact_coordinate_component_count"] == 2
    assert topology["method"] == "exact_2d_endpoint_coordinate_equality_no_snapping"


def test_audit_rejects_duplicate_ids_and_invalid_coordinates():
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "same",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [181, -1.3]]},
                "properties": {},
            },
            {
                "type": "Feature",
                "id": "same",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.9, -1.3]]},
                "properties": {},
            },
        ],
    }

    result = audit_road_network_source(network)

    assert result["status"] == "rejected"
    assert {item["code"] for item in result["errors"]} == {
        "duplicate_source_id", "coordinate_outside_wgs84_domain"
    }


def test_audit_rejects_non_feature_collection():
    try:
        audit_road_network_source({"type": "Feature", "geometry": None})
    except ValueError as error:
        assert "FeatureCollection" in str(error)
    else:
        raise AssertionError("Expected invalid collection to be rejected.")
