from __future__ import annotations

from tessellatum_foundry.planning.gazette_graph import (
    reconstruct_gazette_route,
)
from tessellatum_foundry.planning.gazette_route import (
    parse_gazette_route,
    resolve_road_names,
)


SOURCE = {
    "publication": "Kenya Gazette Vol. CXXVI—No. 226",
    "notice_number": "16879",
    "publication_date": "2024-12-20",
}
ROUTE = {"route_id": "test-1", "origin": "Origin", "destination": "Destination"}


def _network(*, disconnected=False, one_way=False, reverse_beta=False):
    connector_start = 36.82 if disconnected else 36.81
    middle_start = 36.84 if disconnected else 36.82
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature", "id": "road-a",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Alpha Road", **({"oneway": "yes"} if one_way else {})},
            },
            {
                "type": "Feature", "id": "connector",
                "geometry": {"type": "LineString", "coordinates": [[connector_start, -1.3], [connector_start + 0.01, -1.3]]},
                "properties": {},
            },
            {
                "type": "Feature", "id": "road-b",
                "geometry": {"type": "LineString", "coordinates": [[middle_start, -1.3], [middle_start + 0.01, -1.3]]},
                "properties": {
                    "name": "Beta Road",
                    **({"oneway": "yes"} if one_way else {}),
                    **({"oneway": "-1"} if reverse_beta else {}),
                },
            },
        ],
    }


def _parsed(text, network):
    parsed = parse_gazette_route(
        source=SOURCE, route=ROUTE, outbound_text=text
    )
    return resolve_road_names(parsed, network)


def test_reconstructs_connected_ordered_road_sequence_with_lineage():
    network = _network()
    parsed = _parsed("Alpha Road, Beta Road", network)
    result = reconstruct_gazette_route(parsed, network)

    direction = result["directions"][0]
    assert result["status"] == "candidate_needs_review"
    assert direction["status"] == "connected_road_sequence_candidate_needs_review"
    assert direction["geometry"]["type"] == "LineString"
    assert direction["selected_road_anchors"][0]["selected_feature_id"] == "road-a"
    assert direction["selected_road_anchors"][1]["selected_feature_id"] == "road-b"
    assert "connector" in direction["ordered_source_feature_ids"]
    assert direction["ordered_derived_edge_ids"]
    assert result["candidate_geometry"]["features"][0]["properties"]["derived_edge_ids"]
    assert result["geometry_is_operationally_verified"] is False


def test_disconnected_named_roads_return_a_gap_not_a_connector():
    network = _network(disconnected=True)
    parsed = _parsed("Alpha Road, Beta Road", network)
    result = reconstruct_gazette_route(parsed, network)

    direction = result["directions"][0]
    assert direction["status"] == "disconnected_road_sequence"
    assert direction["geometry"] is None
    assert direction["gaps"][0]["instruction_sequence"] == 1
    assert result["candidate_geometry"]["features"] == []


def test_one_way_direction_is_respected_when_metadata_is_explicit():
    network = _network(one_way=True)
    parsed = _parsed("Beta Road, Alpha Road", network)
    result = reconstruct_gazette_route(parsed, network)

    direction = result["directions"][0]
    assert direction["status"] == "disconnected_road_sequence"
    assert direction["geometry"] is None


def test_reverse_oneway_value_is_respected():
    network = _network(reverse_beta=True)
    parsed = _parsed("Beta Road, Alpha Road", network)
    result = reconstruct_gazette_route(parsed, network)

    direction = result["directions"][0]
    assert direction["status"] == "connected_road_sequence_candidate_needs_review"
    assert direction["selected_road_anchors"][0]["selected_feature_id"] == "road-b"
    assert direction["selected_road_anchors"][1]["selected_feature_id"] == "road-a"



def test_explicit_terminal_anchors_constrain_candidate_start_and_end():
    network = _network()
    parsed = _parsed("Alpha Road, Beta Road", network)
    parsed["route"]["origin_anchor"] = {
        "coordinates": [36.805, -1.3],
        "source_id": "terminal-origin",
        "max_snap_distance_m": 30,
    }
    parsed["route"]["destination_anchor"] = {
        "coordinates": [36.825, -1.3],
        "source_id": "terminal-destination",
        "max_snap_distance_m": 30,
    }

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]
    assert direction["status"] == "connected_road_sequence_candidate_needs_review", direction
    coordinates = direction["geometry"]["coordinates"]

    assert direction["status"] == "connected_road_sequence_candidate_needs_review"
    assert abs(coordinates[0][0] - 36.805) < 0.00001
    assert abs(coordinates[-1][0] - 36.825) < 0.00001
    assert direction["terminal_anchors"]["used"] is True
    assert direction["terminal_anchors"]["origin"]["source_id"] == "terminal-origin"
    assert direction["terminal_anchors"]["destination"]["source_id"] == "terminal-destination"


def test_terminal_anchor_outside_snap_tolerance_returns_no_geometry():
    network = _network()
    parsed = _parsed("Alpha Road, Beta Road", network)
    parsed["route"]["origin_anchor"] = {
        "coordinates": [36.805, -1.29],
        "source_id": "distant-origin",
        "max_snap_distance_m": 20,
    }
    parsed["route"]["destination_anchor"] = {
        "coordinates": [36.825, -1.3],
        "source_id": "terminal-destination",
        "max_snap_distance_m": 20,
    }

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "terminal_anchor_outside_snap_tolerance"
    assert direction["geometry"] is None
    assert direction["gaps"][0]["terminal"] == "origin"


def test_terminal_anchors_must_be_supplied_as_a_pair():
    network = _network()
    parsed = _parsed("Alpha Road, Beta Road", network)
    parsed["route"]["origin_anchor"] = {
        "coordinates": [36.805, -1.3],
        "source_id": "terminal-origin",
    }

    try:
        reconstruct_gazette_route(parsed, network)
    except ValueError as error:
        assert "both route.origin_anchor and route.destination_anchor" in str(error)
    else:
        raise AssertionError("A single terminal anchor must not silently fall back to arbitrary road anchors.")
