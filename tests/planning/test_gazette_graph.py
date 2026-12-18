from __future__ import annotations

import json
from pathlib import Path

from tessellatum_foundry.planning.gazette_graph import (
    reconstruct_gazette_route,
)
from tessellatum_foundry.planning.gazette_route import (
    parse_gazette_route,
    resolve_road_names,
    resolve_place_references,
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
    assert direction["connector_source_feature_ids"] == ["connector"]
    assert direction["ordered_source_feature_ids"].index("road-a") < direction["ordered_source_feature_ids"].index("road-b")
    assert direction["ordered_derived_edge_ids"]
    assert result["candidate_geometry"]["features"][0]["properties"]["derived_edge_ids"]
    assert result["geometry_is_operationally_verified"] is False


def test_partial_directional_result_is_not_labelled_as_a_complete_candidate():
    network = _network()
    parsed = _parsed("Alpha Road, Beta Road", network)
    returning = json.loads(json.dumps(parsed["directions"][0]))
    returning["direction"] = "return"
    returning["instructions"][1]["matches"] = [{"feature_id": "missing-return-road"}]
    parsed["directions"].append(returning)

    result = reconstruct_gazette_route(parsed, network)

    outbound, returning_result = result["directions"]
    assert outbound["geometry"] is not None
    assert returning_result["geometry"] is None
    assert returning_result["status"] == "disconnected_road_sequence"
    assert result["status"] == "partial_candidate_needs_review"
    assert len(result["candidate_geometry"]["features"]) == 1
    assert result["candidate_geometry"]["features"][0]["properties"]["direction"] == "outbound"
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


def _place_gazetteer():
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature", "id": "place-kikuyu",
                "geometry": {"type": "Point", "coordinates": [36.663, -1.245]},
                "properties": {
                    "name": "Kikuyu Town", "aliases": ["Kikuyu"],
                    "source": "authoritative-terminal-register",
                    "source_version": "2026-01", "licence": "CC-BY-4.0",
                    "feature_type": "terminal",
                },
            },
            {
                "type": "Feature", "id": "place-eastleigh",
                "geometry": {"type": "Point", "coordinates": [36.845, -1.276]},
                "properties": {
                    "name": "Eastleigh Section 3", "aliases": ["Eastleigh 3"],
                    "source": "authoritative-terminal-register",
                    "source_version": "2026-01", "licence": "CC-BY-4.0",
                    "feature_type": "terminal",
                },
            },
        ],
    }


def test_place_gazetteer_resolves_unique_terminal_candidates_with_lineage():
    parsed = parse_gazette_route(
        source=SOURCE,
        route={"route_id": "1", "origin": "Kikuyu Town", "destination": "Eastleigh Section 3"},
        outbound_text="Alpha Road, Kikuyu Town",
    )
    result = resolve_place_references(parsed, _place_gazetteer())
    origin = result["route"]["place_resolution"]["origin"]
    destination = result["route"]["place_resolution"]["destination"]

    assert origin["status"] == "unique_candidate_needs_review"
    assert origin["matches"][0]["source_id"] == "place-kikuyu"
    assert origin["matches"][0]["source_version"] == "2026-01"
    assert destination["matches"][0]["coordinates"] == [36.845, -1.276]
    assert origin["anchor_approved"] is False


def test_place_gazetteer_alias_is_exact_after_normalization():
    parsed = parse_gazette_route(
        source=SOURCE,
        route={"route_id": "1", "origin": "Kikuyu", "destination": "Eastleigh 3"},
        outbound_text="Alpha Road",
    )
    result = resolve_place_references(parsed, _place_gazetteer())
    assert result["route"]["place_resolution"]["origin"]["matches"][0]["source_id"] == "place-kikuyu"
    assert result["route"]["place_resolution"]["destination"]["matches"][0]["source_id"] == "place-eastleigh"


def test_place_gazetteer_ambiguous_names_remain_candidates_not_anchors():
    gazetteer = _place_gazetteer()
    duplicate = dict(gazetteer["features"][0])
    duplicate["id"] = "place-kikuyu-2"
    duplicate["properties"] = {**duplicate["properties"], "source_version": "2026-02"}
    gazetteer["features"].append(duplicate)
    parsed = parse_gazette_route(
        source=SOURCE,
        route={"route_id": "1", "origin": "Kikuyu Town", "destination": "Eastleigh Section 3"},
        outbound_text="Alpha Road",
    )
    result = resolve_place_references(parsed, gazetteer)
    origin = result["route"]["place_resolution"]["origin"]
    assert origin["status"] == "ambiguous"
    assert len(origin["matches"]) == 2
    assert origin["anchor_approved"] is False


def test_place_gazetteer_unresolved_name_is_explicit():
    parsed = parse_gazette_route(
        source=SOURCE,
        route={"route_id": "1", "origin": "Unknown Terminal", "destination": "Eastleigh Section 3"},
        outbound_text="Unknown Market",
    )
    result = resolve_place_references(parsed, _place_gazetteer())
    assert result["route"]["place_resolution"]["origin"]["status"] == "unresolved"
    instruction = result["directions"][0]["instructions"][0]
    assert instruction["place_resolution_status"] == "unresolved"



def test_unrelated_named_road_cannot_be_used_as_an_implicit_connector():
    network = _network()
    network["features"][1]["properties"] = {"name": "Shortcut Road"}
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "disconnected_road_sequence"
    assert direction["geometry"] is None
    assert direction["gaps"][0]["instruction_sequence"] == 1


def test_unnamed_explicit_network_connector_is_reported_separately():
    network = _network()
    parsed = _parsed("Alpha Road, Beta Road", network)
    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["connector_source_feature_ids"] == ["connector"]
    assert direction["ordered_source_feature_ids"] == ["road-a", "connector", "road-b"]



def test_grade_separated_bridge_crossing_does_not_create_a_connection():
    network = _network()
    network["features"][1]["properties"] = {"bridge": "yes"}
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "disconnected_road_sequence"
    assert direction["geometry"] is None


def test_different_explicit_layer_values_do_not_connect_at_a_crossing():
    network = _network()
    network["features"][1]["properties"] = {"layer": "1"}
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "disconnected_road_sequence"
    assert direction["geometry"] is None


def test_same_grade_intersection_remains_connected():
    network = _network()
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)

    assert result["directions"][0]["status"] == "connected_road_sequence_candidate_needs_review"



def test_explicit_bus_access_prohibition_blocks_route_traversal():
    network = _network()
    network["features"][2]["properties"]["bus"] = "no"
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)

    assert result["directions"][0]["geometry"] is None
    assert result["network_diagnostics"]["bus_access_restricted_feature_ids"] == ["road-b"]


def test_specific_bus_permission_overrides_general_access_prohibition():
    network = _network()
    network["features"][2]["properties"].update({"access": "no", "bus": "yes"})
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)

    assert result["directions"][0]["geometry"] is not None
    assert "road-b" not in result["network_diagnostics"]["bus_access_restricted_feature_ids"]


def test_conditional_bus_access_is_retained_as_unverified_not_silently_approved():
    network = _network()
    network["features"][2]["properties"]["bus"] = "destination"
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)

    assert result["directions"][0]["geometry"] is not None
    assert "road-b" in result["directions"][0]["unverified_bus_access_feature_ids"]
    assert "road-b" in result["network_diagnostics"]["bus_access_unverified_feature_ids"]



def test_notice_16879_two_pilot_route_fixtures_parse_outbound_and_return():
    fixture_path = (
        Path(__file__).parents[1]
        / "fixtures"
        / "gazette_routes"
        / "notice-16879-pilot-routes.json"
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert fixture["source"]["notice_number"] == "16879"
    assert fixture["source"]["action"].startswith("Gazette Notice 4479")

    assert [route["route_id"] for route in fixture["pilot_routes"]] == [
        "GN16879-01", "GN16879-02"
    ]
    for route in fixture["pilot_routes"]:
        parsed = parse_gazette_route(
            source=fixture["source"],
            route={
                "route_id": route["route_id"],
                "origin": route["start"],
                "destination": route["end"],
            },
            outbound_text=route["outbound_text"],
            return_text=route["return_text"],
        )
        assert [item["direction"] for item in parsed["directions"]] == [
            "outbound", "return"
        ]
        assert parsed["route"]["route_id"] == route["route_id"]
        assert all(direction["instructions"] for direction in parsed["directions"])



def test_turn_restriction_searches_an_unnamed_compliant_detour():
    network = {
        "type": "FeatureCollection",
        "turn_restrictions": [{
            "id": "no-alpha-to-beta",
            "source_id": "synthetic-authority",
            "from_feature_id": "road-a",
            "to_feature_id": "road-b",
            "via_coordinates": [36.81, -1.3],
            "restriction": "no_straight_on",
        }],
        "features": [
            {
                "type": "Feature", "id": "road-a",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Alpha Road"},
            },
            {
                "type": "Feature", "id": "road-b",
                "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                "properties": {"name": "Beta Road"},
            },
            {
                "type": "Feature", "id": "detour-1",
                "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.81, -1.29]]},
                "properties": {},
            },
            {
                "type": "Feature", "id": "detour-2",
                "geometry": {"type": "LineString", "coordinates": [[36.81, -1.29], [36.82, -1.29]]},
                "properties": {},
            },
            {
                "type": "Feature", "id": "detour-3",
                "geometry": {"type": "LineString", "coordinates": [[36.82, -1.29], [36.82, -1.3]]},
                "properties": {},
            },
        ],
    }
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "connected_road_sequence_candidate_needs_review"
    assert direction["geometry"] is not None
    assert "detour-1" in direction["ordered_source_feature_ids"]
    assert "detour-2" in direction["ordered_source_feature_ids"]
    assert "detour-3" in direction["ordered_source_feature_ids"]
    assert "road-b" in direction["ordered_source_feature_ids"]
    assert direction.get("turn_restriction_violations", []) == []


def _restricted_direct_network(*, exception=None, via=(36.81, -1.3)):
    rule = {
        "id": "no-alpha-to-beta",
        "source_id": "synthetic-authority",
        "from_feature_id": "road-a",
        "to_feature_id": "road-b",
        "via_coordinates": list(via),
        "restriction": "no_straight_on",
    }
    if exception is not None:
        rule["except"] = exception
    return {
        "type": "FeatureCollection",
        "turn_restrictions": [rule],
        "features": [
            {
                "type": "Feature", "id": "road-a",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Alpha Road"},
            },
            {
                "type": "Feature", "id": "road-b",
                "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                "properties": {"name": "Beta Road"},
            },
        ],
    }


def test_turn_restriction_blocks_when_no_compliant_detour_exists():
    network = _restricted_direct_network()
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "blocked_by_turn_restriction"
    assert direction["geometry"] is None
    assert direction["turn_restriction_violations"][0]["restriction"] == "no_straight_on"


def test_turn_restriction_via_tolerance_prevents_unrelated_junction_match():
    network = _restricted_direct_network(via=(36.81, -1.301))
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "connected_road_sequence_candidate_needs_review"
    assert direction["geometry"] is not None


def test_bus_exception_exempts_bus_profile_from_turn_restriction():
    network = _restricted_direct_network(exception=["bus"])
    parsed = _parsed("Alpha Road, Beta Road", network)

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "connected_road_sequence_candidate_needs_review"
    assert direction["geometry"] is not None


def test_approved_intermediate_place_anchor_is_visited_between_gazette_road_stages():
    network = _network()
    parsed = _parsed("Alpha Road, GPO, Beta Road", network)
    parsed["directions"][0]["instruction_anchors"] = [{
        "sequence": 1,
        "source_id": "place-gpo",
        "coordinates": [36.815, -1.3],
        "max_snap_distance_m": 30,
        "role": "landmark",
    }]

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "connected_road_sequence_candidate_needs_review"
    assert direction["geometry"] is not None
    assert direction["intermediate_place_anchors"][0]["source_id"] == "place-gpo"
    assert direction["intermediate_place_anchors"][0]["snap_diagnostic"]["status"] == "snapped"
    assert direction["ordered_source_feature_ids"] == ["road-a", "connector", "road-b"]


def test_intermediate_place_anchor_outside_snap_tolerance_blocks_geometry():
    network = _network()
    parsed = _parsed("Alpha Road, GPO, Beta Road", network)
    parsed["directions"][0]["instruction_anchors"] = [{
        "sequence": 1,
        "source_id": "distant-gpo",
        "coordinates": [36.815, -1.29],
        "max_snap_distance_m": 10,
    }]

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "intermediate_anchor_requires_review"
    assert direction["geometry"] is None


def test_intermediate_place_anchor_must_match_a_nonroad_gazette_instruction():
    network = _network()
    parsed = _parsed("Alpha Road, Beta Road", network)
    parsed["directions"][0]["instruction_anchors"] = [{
        "sequence": 1,
        "source_id": "not-a-place-instruction",
        "coordinates": [36.815, -1.3],
        "max_snap_distance_m": 30,
    }]

    try:
        reconstruct_gazette_route(parsed, network)
    except ValueError as error:
        assert "does not identify a place instruction" in str(error)
    else:
        raise AssertionError("An anchor cannot be attached to a road instruction or nonexistent stage.")


def test_turn_restriction_is_enforced_when_intermediate_anchor_is_at_restricted_junction():
    network = _restricted_direct_network()
    parsed = _parsed("Alpha Road, GPO, Beta Road", network)
    parsed["directions"][0]["instruction_anchors"] = [{
        "sequence": 1,
        "source_id": "junction-gpo",
        "coordinates": [36.81, -1.3],
        "max_snap_distance_m": 10,
        "role": "junction",
    }]

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]

    assert direction["status"] == "blocked_by_turn_restriction"
    assert direction["geometry"] is None
    assert direction["turn_restriction_violations"][0]["restriction"] == "no_straight_on"


def test_out_of_order_intermediate_anchor_before_first_road_fails_closed():
    network = _network()
    parsed = _parsed("GPO, Alpha Road, Beta Road", network)
    parsed["directions"][0]["instruction_anchors"] = [{
        "sequence": 0,
        "source_id": "place-gpo",
        "coordinates": [36.805, -1.3],
        "max_snap_distance_m": 30,
    }]

    result = reconstruct_gazette_route(parsed, network)

    assert result["directions"][0]["status"] == "intermediate_anchor_precedes_first_road"
    assert result["directions"][0]["geometry"] is None


def test_multiple_intermediate_anchors_are_visited_in_gazette_sequence():
    network = _network()
    network["features"][1]["properties"]["oneway"] = "yes"
    parsed = _parsed("Alpha Road, GPO, Market Square, Beta Road", network)
    parsed["directions"][0]["instruction_anchors"] = [
        {
            "sequence": 1, "source_id": "place-gpo",
            "coordinates": [36.815, -1.3], "max_snap_distance_m": 20,
        },
        {
            "sequence": 2, "source_id": "place-market",
            "coordinates": [36.818, -1.3], "max_snap_distance_m": 20,
        },
    ]

    result = reconstruct_gazette_route(parsed, network)
    direction = result["directions"][0]
    coordinates = direction["geometry"]["coordinates"]
    gpo_index = next(i for i, point in enumerate(coordinates) if abs(point[0] - 36.815) < 0.00001)
    market_index = next(i for i, point in enumerate(coordinates) if abs(point[0] - 36.818) < 0.00001)

    assert direction["status"] == "connected_road_sequence_candidate_needs_review"
    assert [item["instruction_sequence"] for item in direction["intermediate_place_anchors"]] == [1, 2]
    assert gpo_index < market_index


def test_reverse_order_intermediate_anchors_do_not_get_silently_reordered():
    network = _network()
    network["features"][1]["properties"]["oneway"] = "yes"
    parsed = _parsed("Alpha Road, Market Square, GPO, Beta Road", network)
    parsed["directions"][0]["instruction_anchors"] = [
        {
            "sequence": 1, "source_id": "place-market",
            "coordinates": [36.818, -1.3], "max_snap_distance_m": 20,
        },
        {
            "sequence": 2, "source_id": "place-gpo",
            "coordinates": [36.815, -1.3], "max_snap_distance_m": 20,
        },
    ]

    result = reconstruct_gazette_route(parsed, network)

    assert result["directions"][0]["status"] == "intermediate_anchor_disconnected"
    assert result["directions"][0]["geometry"] is None


def test_return_direction_reverses_terminals_and_uses_its_own_ordered_place_anchor():
    network = _network()
    parsed = parse_gazette_route(
        source=SOURCE,
        route={"route_id": "test-return", "origin": "Origin", "destination": "Destination"},
        outbound_text="Alpha Road, GPO, Beta Road",
        return_text="Beta Road, Market Square, Alpha Road",
    )
    parsed = resolve_road_names(parsed, network)
    parsed["route"]["origin_anchor"] = {
        "coordinates": [36.8, -1.3], "source_id": "terminal-origin",
        "max_snap_distance_m": 20,
    }
    parsed["route"]["destination_anchor"] = {
        "coordinates": [36.83, -1.3], "source_id": "terminal-destination",
        "max_snap_distance_m": 20,
    }
    parsed["directions"][1]["instruction_anchors"] = [{
        "sequence": 1, "source_id": "place-market",
        "coordinates": [36.815, -1.3], "max_snap_distance_m": 20,
        "role": "landmark",
    }]

    result = reconstruct_gazette_route(parsed, network)
    returning = next(item for item in result["directions"] if item["direction"] == "return")
    coordinates = returning["geometry"]["coordinates"]

    assert returning["status"] == "connected_road_sequence_candidate_needs_review"
    assert abs(coordinates[0][0] - 36.83) < 0.00001
    assert abs(coordinates[-1][0] - 36.8) < 0.00001
    assert returning["intermediate_place_anchors"][0]["source_id"] == "place-market"
    assert returning["intermediate_place_anchors"][0]["instruction_sequence"] == 1
