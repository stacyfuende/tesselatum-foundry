from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from urllib.parse import parse_qs

import pytest

from tessellatum_foundry.sources.openstreetmap import (
    BoundingBox,
    OpenStreetMapAcquisitionError,
    acquire_current_roads,
    build_overpass_query,
    build_overpass_way_ids_query,
    acquire_current_ways,
    acquire_named_place_candidates,
    build_named_place_query,
)


def _response() -> bytes:
    return json.dumps({
        "version": 0.6,
        "generator": "Overpass API",
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {
                "type": "way", "id": 100, "version": 4,
                "timestamp": "2026-12-12T09:00:00Z", "changeset": 50,
                "user": "mapper", "uid": 7,
                "tags": {"highway": "primary", "name": "Example Road"},
                "geometry": [{"lat": -1.30, "lon": 36.80}, {"lat": -1.31, "lon": 36.81}],
            },
            {
                "type": "way", "id": 101, "version": 3,
                "timestamp": "2026-12-12T09:10:00Z",
                "tags": {"highway": "secondary", "name": "Supporting Road"},
                "geometry": [{"lat": -1.31, "lon": 36.81}, {"lat": -1.32, "lon": 36.82}],
            },
            {
                "type": "relation", "id": 200, "version": 2,
                "timestamp": "2026-12-12T09:30:00Z",
                "tags": {"type": "restriction", "restriction": "no_left_turn"},
                "members": [
                    {"type": "way", "ref": 100, "role": "from"},
                    {"type": "node", "ref": 300, "role": "via", "lat": -1.31, "lon": 36.81},
                    {"type": "way", "ref": 101, "role": "to"},
                ],
            },
        ],
    }).encode()


def test_builds_bounded_query_for_roads_and_turn_restriction_relations():
    query = build_overpass_query(BoundingBox(36.7, -1.4, 36.9, -1.2))
    assert 'way["highway"]' in query
    assert 'relation["type"="restriction"]' in query
    assert "out geom meta" in query


@pytest.mark.parametrize("bbox", [
    BoundingBox(36.9, -1.4, 36.7, -1.2),
    BoundingBox(36.7, -1.4, 37.3, -1.2),
])
def test_rejects_invalid_or_oversized_bounding_boxes(bbox):
    with pytest.raises(ValueError):
        build_overpass_query(bbox)


def test_acquisition_preserves_osm_metadata_and_raw_provenance():
    calls = []

    def transport(endpoint, payload, timeout, user_agent):
        calls.append((endpoint, parse_qs(payload.decode())["data"][0], timeout, user_agent))
        return _response()

    result = acquire_current_roads(
        BoundingBox(36.7, -1.4, 36.9, -1.2),
        transport=transport,
        retrieved_at=datetime(2026, 12, 12, 10, 5, tzinfo=UTC),
    )
    feature = result.feature_collection["features"][0]

    assert len(calls) == 1
    assert calls[0][0] == "https://overpass-api.de/api/interpreter"
    assert "TessellatumFoundry" in calls[0][3]
    assert feature["id"] == "way/100"
    assert feature["properties"]["osm_version"] == 4
    assert feature["properties"]["osm_timestamp"] == "2026-12-12T09:00:00Z"
    assert feature["properties"]["highway"] == "primary"
    assert result.restriction_relations[0]["id"] == 200
    assert result.acquisition["restriction_relation_count"] == 1
    assert result.acquisition["source_timestamp"] == "2026-12-12T10:00:00Z"
    assert result.acquisition["raw_response_sha256"]
    assert result.raw_response == _response()
    assert result.acquisition["licence"] == "Open Database License (ODbL) 1.0"


def test_missing_access_tags_are_not_filled_or_assumed():
    result = acquire_current_roads(
        BoundingBox(36.7, -1.4, 36.9, -1.2),
        transport=lambda *_: _response(),
    )
    properties = result.feature_collection["features"][0]["properties"]
    assert "access" not in properties
    assert "bus" not in properties
    assert any("missing OSM tag is unknown" in note for note in result.acquisition["coverage_notes"])


def test_rejects_failed_or_malformed_overpass_responses():
    bbox = BoundingBox(36.7, -1.4, 36.9, -1.2)
    with pytest.raises(OpenStreetMapAcquisitionError):
        acquire_current_roads(bbox, transport=lambda *_: b"<html>error</html>")
    with pytest.raises(OpenStreetMapAcquisitionError):
        acquire_current_roads(
            bbox,
            transport=lambda *_: json.dumps({"remark": "timeout", "elements": []}).encode(),
        )


def test_requires_https_and_timezone_aware_retrieval_time():
    bbox = BoundingBox(36.7, -1.4, 36.9, -1.2)
    with pytest.raises(ValueError):
        acquire_current_roads(bbox, endpoint="http://overpass.example/api")
    with pytest.raises(ValueError):
        acquire_current_roads(
            bbox,
            transport=lambda *_: _response(),
            retrieved_at=datetime(2026, 12, 12, 10, 5),
        )


def test_route_scoped_query_requests_only_way_ids_and_referencing_restrictions():
    query = build_overpass_way_ids_query([100, 200, 100])
    assert "way(id:100,200)" in query
    assert "rel(bw.routeways)" in query
    assert "way(r.restrictions)" in query
    assert "\\n" not in query
    assert "\n" in query
    assert "bbox" not in query
    with pytest.raises(ValueError):
        build_overpass_way_ids_query([0])
    with pytest.raises(ValueError):
        build_overpass_way_ids_query([True])


def test_route_scoped_acquisition_records_requested_missing_and_returned_ids():
    calls = []

    def transport(endpoint, payload, timeout, user_agent):
        calls.append(parse_qs(payload.decode())["data"][0])
        return _response()

    result = acquire_current_ways(
        [100, 999],
        transport=transport,
        retrieved_at=datetime(2026, 12, 12, 10, 5, tzinfo=UTC),
    )
    assert len(calls) == 1
    assert "way(id:100,999)" in calls[0]
    assert "rel(bw.routeways)" in calls[0]
    assert "way(r.restrictions)" in calls[0]
    assert result.acquisition["requested_osm_way_ids"] == [100, 999]
    assert result.acquisition["acquired_osm_way_ids"] == [100, 101]
    assert result.acquisition["restriction_member_way_ids"] == [100, 101]
    assert result.acquisition["acquired_restriction_member_way_ids"] == [100, 101]
    assert result.acquisition["missing_restriction_member_way_ids"] == []
    assert result.acquisition["missing_osm_way_ids"] == [999]
    assert result.acquisition["area_of_interest_wgs84"] is None
    assert result.feature_collection["features"][0]["id"] == "way/100"
    assert result.feature_collection["features"][0]["properties"]["route_way_requested"] is True
    assert result.feature_collection["features"][0]["properties"]["restriction_member_support"] is False
    assert result.feature_collection["features"][1]["id"] == "way/101"
    assert result.feature_collection["features"][1]["properties"]["route_way_requested"] is False
    assert result.feature_collection["features"][1]["properties"]["restriction_member_support"] is True
    assert result.restriction_relations[0]["id"] == 200


def test_named_place_query_is_exact_name_and_route_bbox_scoped():
    query = build_named_place_query(
        ["Kikuyu Town", "Eastleigh Section 3"],
        BoundingBox(36.75, -1.35, 36.9, -1.2),
    )
    assert 'node[~"^(?:name|name:en|official_name|alt_name)$"' in query
    assert 'way[~"^(?:name|name:en|official_name|alt_name)$"' in query
    assert 'relation[~"^(?:name|name:en|official_name|alt_name)$"' in query
    assert re.escape("Kikuyu Town") in query
    assert re.escape("Eastleigh Section 3") in query
    assert "36.75" in query and "-1.35" in query
    assert "highway" not in query
    assert "out center meta tags" in query
    with pytest.raises(ValueError):
        build_named_place_query([""], BoundingBox(36.75, -1.35, 36.9, -1.2))
    with pytest.raises(ValueError):
        build_named_place_query(["x"] * 101, BoundingBox(36.75, -1.35, 36.9, -1.2))


def test_named_place_acquisition_preserves_exact_candidates_and_osm_lineage():
    response = json.dumps({
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {
                "type": "node", "id": 1, "version": 4,
                "timestamp": "2026-12-12T09:00:00Z",
                "lat": -1.30, "lon": 36.80,
                "tags": {"name": "Kikuyu Town", "place": "town"},
            },
            {
                "type": "way", "id": 2, "version": 8,
                "timestamp": "2026-12-12T09:10:00Z",
                "center": {"lat": -1.25, "lon": 36.85},
                "tags": {"name": "Eastleigh Section 3", "name:en": "Eastleigh Section 3", "amenity": "market"},
            },
            {
                "type": "relation", "id": 3, "version": 2,
                "timestamp": "2026-12-12T09:20:00Z",
                "center": {"lat": -1.28, "lon": 36.82},
                "tags": {"name": "Waithaka", "place": "suburb"},
            },
            {
                "type": "node", "id": 4,
                "lat": -1.31, "lon": 36.81,
                "tags": {"name": "Different Place"},
            },
        ],
    }).encode()
    calls = []
    def transport(endpoint, payload, timeout, user_agent):
        calls.append((endpoint, parse_qs(payload.decode())["data"][0], timeout, user_agent))
        return response

    result = acquire_named_place_candidates(
        ["Kikuyu Town", "Eastleigh Section 3", "Waithaka"],
        BoundingBox(36.75, -1.35, 36.9, -1.2),
        transport=transport,
        retrieved_at=datetime(2026, 12, 12, 10, 5, tzinfo=UTC),
    )
    features = result["feature_collection"]["features"]
    assert [item["id"] for item in features] == ["node/1", "way/2", "relation/3"]
    assert features[0]["geometry"]["coordinates"] == [36.8, -1.3]
    assert features[1]["geometry"]["coordinates"] == [36.85, -1.25]
    assert features[1]["properties"]["feature_type"] == "market"
    assert features[1]["properties"]["osm_version"] == 8
    assert result["acquisition"]["candidate_feature_count"] == 3
    assert result["acquisition"]["source_timestamp"] == "2026-12-12T10:00:00Z"
    assert result["acquisition"]["licence"] == "Open Database License (ODbL) 1.0"
    assert result["raw_response"] == response
    assert "TessellatumFoundry" in calls[0][3]
    assert re.escape("Kikuyu Town") in calls[0][1]


def test_named_place_acquisition_returns_explicit_empty_result_not_invented_candidates():
    response = json.dumps({"elements": []}).encode()
    result = acquire_named_place_candidates(
        ["Missing Terminal"],
        BoundingBox(36.75, -1.35, 36.9, -1.2),
        transport=lambda *_: response,
    )
    assert result["feature_collection"]["features"] == []
    assert result["acquisition"]["candidate_feature_count"] == 0
    assert result["acquisition"]["requested_place_names"] == ["Missing Terminal"]


def test_named_place_acquisition_rejects_http_and_incomplete_provider_responses():
    bbox = BoundingBox(36.75, -1.35, 36.9, -1.2)
    with pytest.raises(ValueError):
        acquire_named_place_candidates(
            ["Kikuyu Town"], bbox, endpoint="http://overpass.example/api"
        )
    with pytest.raises(OpenStreetMapAcquisitionError):
        acquire_named_place_candidates(
            ["Kikuyu Town"], bbox, transport=lambda *_: b'{"remark":"timeout","elements":[]}'
        )


def test_named_road_query_expands_common_gazette_suffix_abbreviations():
    from tessellatum_foundry.sources.openstreetmap import build_named_road_query
    query = build_named_road_query(
        ["Ronald Ngala St.", "Gen Waruingi St.", "Ist Avenue"],
        BoundingBox(36.7, -1.4, 36.9, -1.2),
    )
    assert re.escape("ronald ngala street") in query
    assert re.escape("gen waruingi street") in query
    assert re.escape("ist avenue") in query
    assert 'way["highway"]' in query
    assert "rel(bw.gazetteroads)" in query
    assert "way(r.gazetterestrictions)" in query
    assert "36.7" in query and "-1.4" in query


def test_named_road_acquisition_normalizes_gazette_abbreviation_against_osm_full_name():
    from tessellatum_foundry.sources.openstreetmap import acquire_named_road_candidates
    response = json.dumps({
        "osm3s": {"timestamp_osm_base": "2026-12-16T10:00:00Z"},
        "elements": [{
            "type": "way", "id": 987, "version": 2,
            "timestamp": "2026-12-16T09:00:00Z",
            "geometry": [{"lon": 36.8, "lat": -1.3}, {"lon": 36.81, "lat": -1.31}],
            "tags": {"highway": "primary", "name": "Ronald Ngala Street"},
        }, {
            "type": "relation", "id": 654, "version": 1,
            "tags": {"type": "restriction", "restriction": "no_left_turn"},
            "members": [
                {"type": "way", "ref": 987, "role": "from"},
                {"type": "way", "ref": 988, "role": "to"},
            ],
        }, {
            "type": "way", "id": 988, "version": 4,
            "geometry": [{"lon": 36.81, "lat": -1.31}, {"lon": 36.82, "lat": -1.32}],
            "tags": {"highway": "secondary", "name": "Unrelated Support Road"},
        }],
    }).encode()
    result = acquire_named_road_candidates(
        ["Ronald Ngala St."],
        BoundingBox(36.7, -1.4, 36.9, -1.2),
        transport=lambda *_: response,
        retrieved_at=datetime(2026, 12, 16, 10, 5, tzinfo=UTC),
    )
    features = result.feature_collection["features"]
    assert len(features) == 2
    candidate = next(feature for feature in features if feature["properties"]["osm_id"] == 987)
    assert candidate["properties"]["gazette_name_candidate"] is True
    support = next(feature for feature in features if feature["properties"]["osm_id"] == 988)
    assert support["properties"]["restriction_member_support"] is True
    assert support["properties"]["gazette_name_candidate"] is False
    assert result.restriction_relations[0]["id"] == 654
    assert result.acquisition["restriction_relation_count"] == 1
    assert result.acquisition["missing_restriction_member_way_ids"] == []
