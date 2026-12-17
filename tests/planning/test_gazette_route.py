from __future__ import annotations

import pytest

from tessellatum_foundry.planning.gazette_route import (
    GazetteRouteError,
    parse_gazette_route,
    resolve_road_names,
)


SOURCE = {
    "publication": "Kenya Gazette Vol. CXXVI—No. 226",
    "notice_number": "16879",
    "publication_date": "2024-12-20",
    "page": "6279",
}
ROUTE = {"route_id": "1", "origin": "Kikuyu Town", "destination": "Eastleigh Section 3"}
OUTBOUND = (
    "Kikuyu Road–Waithaka, Naivasha Road – Kawangware, Ngong Road, "
    "Junction Mall, Adams Arcade, Prestige Mall, KMTC, Community, Serena, "
    "Kenyatta Avenue, GPO, ICEA, Ambassadeur –Ronald Ngala St. –Kariokor – "
    "Gen Waruingi St., Ist Avenue–19th St."
)
RETURN = "Race Course –St. Peters, Clavers Church, Uyoma St., Tusker, Kencom"


def test_parser_preserves_source_and_separates_directions():
    result = parse_gazette_route(
        source=SOURCE, route=ROUTE, outbound_text=OUTBOUND, return_text=RETURN
    )
    assert result["source"]["source_text_preserved"] is True
    assert result["directions"][0]["source_text"] == OUTBOUND
    assert result["directions"][1]["source_text"] == RETURN
    assert result["directions"][0]["instructions"][0]["source_text"] == "Kikuyu Road"
    assert result["directions"][0]["instructions"][0]["instruction_type"] == "road"
    assert result["directions"][0]["instructions"][1]["source_text"] == "Waithaka"
    assert result["directions"][0]["instructions"][1]["instruction_type"] == "landmark"
    assert result["directions"][0]["instructions"][-1]["source_text"] == "19th St."
    assert result["directions"][1]["direction"] == "return"
    # "St. Peters" is the Saint Peters landmark, not a street reference.
    assert result["directions"][1]["instructions"][1]["instruction_type"] == "landmark"
    assert result["directions"][1]["instructions"][1]["normalized_text"] == "saint peters"


def test_exact_name_resolver_returns_stable_candidates_and_keeps_ambiguity():
    parsed = parse_gazette_route(
        source=SOURCE, route=ROUTE, outbound_text="Kikuyu Road, Ngong Road, Unknown Road"
    )
    network = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "osm-1", "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]}, "properties": {"name": "Kikuyu Road"}},
            {"type": "Feature", "id": "osm-2", "geometry": {"type": "LineString", "coordinates": [[36.8, -1.2], [36.81, -1.2]]}, "properties": {"name:en": "Ngong Road"}},
            {"type": "Feature", "id": "osm-3", "geometry": {"type": "LineString", "coordinates": [[36.7, -1.2], [36.71, -1.2]]}, "properties": {"name": "Ngong Road"}},
        ],
    }
    result = resolve_road_names(parsed, network)
    instructions = result["directions"][0]["instructions"]
    assert instructions[0]["resolution_status"] == "matched"
    assert instructions[0]["matches"][0]["feature_id"] == "osm-1"
    assert instructions[1]["resolution_status"] == "ambiguous"
    assert {m["feature_id"] for m in instructions[1]["matches"]} == {"osm-2", "osm-3"}
    assert instructions[2]["resolution_status"] == "unresolved"
    assert result["resolution_summary"] == {
        "matched_road_instructions": 1,
        "ambiguous_road_instructions": 1,
        "unresolved_road_instructions": 1,
        "geometry_constructed": False,
    }


def test_name_normalization_handles_abbreviations_and_punctuation():
    parsed = parse_gazette_route(
        source=SOURCE, route=ROUTE, outbound_text="Ronald Ngala St."
    )
    network = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature", "id": "road-x",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
            "properties": {"name": "Ronald Ngala Street"},
        }],
    }
    result = resolve_road_names(parsed, network)
    assert result["directions"][0]["instructions"][0]["resolution_status"] == "matched"


def test_parser_rejects_missing_citation_or_route_fields():
    with pytest.raises(GazetteRouteError):
        parse_gazette_route(source={}, route=ROUTE, outbound_text=OUTBOUND)
    with pytest.raises(GazetteRouteError):
        parse_gazette_route(source=SOURCE, route={"route_id": "1"}, outbound_text=OUTBOUND)


def test_resolver_rejects_non_geojson_network():
    parsed = parse_gazette_route(source=SOURCE, route=ROUTE, outbound_text="Kikuyu Road")
    with pytest.raises(GazetteRouteError):
        resolve_road_names(parsed, {})


def test_resolver_reports_the_actual_name_attribute_and_nonroad_only_routes():
    parsed = parse_gazette_route(
        source=SOURCE, route=ROUTE, outbound_text="Kawangware"
    )
    network = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "road-en",
            "geometry": {
                "type": "LineString",
                "coordinates": [[36.8, -1.3], [36.81, -1.3]],
            },
            "properties": {"name:en": "Kawangware"},
        }],
    }
    result = resolve_road_names(parsed, network)
    instruction = result["directions"][0]["instructions"][0]
    assert instruction["resolution_status"] == "not_a_road_reference"
    assert result["directions"][0]["status"] == "no_road_references"


def test_resolver_reports_the_actual_name_attribute():
    parsed = parse_gazette_route(
        source=SOURCE, route=ROUTE, outbound_text="Kawangware Road"
    )
    network = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "road-en",
            "geometry": {
                "type": "LineString",
                "coordinates": [[36.8, -1.3], [36.81, -1.3]],
            },
            "properties": {"name:en": "Kawangware Road"},
        }],
    }
    result = resolve_road_names(parsed, network)
    match = result["directions"][0]["instructions"][0]["matches"][0]
    assert match["feature_id"] == "road-en"
    assert match["match_attribute"] == "name:en"

def test_restriction_support_way_is_not_a_gazette_road_candidate():
    parsed = parse_gazette_route(
        source=SOURCE, route=ROUTE, outbound_text="Supporting Road"
    )
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "way/100",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.8, -1.3], [36.81, -1.3]],
                },
                "properties": {
                    "name": "Supporting Road",
                    "route_way_requested": False,
                    "restriction_member_support": True,
                },
            },
            {
                "type": "Feature",
                "id": "way/200",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.81, -1.3], [36.82, -1.3]],
                },
                "properties": {
                    "name": "Supporting Road",
                    "route_way_requested": True,
                    "restriction_member_support": False,
                },
            },
        ],
    }
    result = resolve_road_names(parsed, network)
    instruction = result["directions"][0]["instructions"][0]
    assert instruction["resolution_status"] == "matched"
    assert [match["feature_id"] for match in instruction["matches"]] == ["way/200"]


def test_legacy_network_without_route_way_flag_remains_searchable():
    parsed = parse_gazette_route(
        source=SOURCE, route=ROUTE, outbound_text="Kikuyu Road"
    )
    network = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "legacy-way",
            "geometry": {
                "type": "LineString",
                "coordinates": [[36.8, -1.3], [36.81, -1.3]],
            },
            "properties": {"name": "Kikuyu Road"},
        }],
    }
    result = resolve_road_names(parsed, network)
    assert result["directions"][0]["instructions"][0]["matches"][0]["feature_id"] == "legacy-way"
