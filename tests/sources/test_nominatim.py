from __future__ import annotations

import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest

from tessellatum_foundry.sources.nominatim import (
    NominatimAcquisitionError,
    build_search_url,
    discover_named_places,
)


def test_search_url_uses_country_filter_and_bounded_candidate_count():
    url = build_search_url("  Kikuyu   Town ", country_codes="ke")
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    assert parsed.scheme == "https"
    assert query["q"] == ["Kikuyu Town"]
    assert query["countrycodes"] == ["ke"]
    assert query["format"] == ["jsonv2"]
    assert query["limit"] == ["8"]


def test_discovery_preserves_all_candidates_and_provenance():
    responses = [
        [
            {"osm_type": "node", "osm_id": 101, "lon": "36.8", "lat": "-1.3",
             "name": "Kikuyu", "display_name": "Kikuyu, Kiambu, Kenya", "importance": 0.7},
            {"osm_type": "way", "osm_id": 102, "lon": "36.81", "lat": "-1.31",
             "name": "Kikuyu Town", "display_name": "Kikuyu Town, Kenya", "importance": 0.5},
        ],
        [],
    ]
    calls = []
    sleeps = []

    def transport(url, timeout, user_agent):
        calls.append((url, timeout, user_agent))
        return json.dumps(responses[len(calls) - 1]).encode()

    result = discover_named_places(
        ["Kikuyu Town", "Eastleigh Section 3"],
        country_codes="ke",
        transport=transport,
        sleep=sleeps.append,
        retrieved_at=datetime(2026, 12, 17, 10, 0, tzinfo=UTC),
    )
    assert len(calls) == 2
    assert len(sleeps) == 1 and sleeps[0] >= 1.0
    assert "TessellatumFoundry" in calls[0][2]
    assert len(result.feature_collection["features"]) == 2
    assert result.feature_collection["features"][0]["id"] == "nominatim/node/101"
    assert result.feature_collection["features"][1]["properties"]["source_rank"] == 2
    assert result.acquisition["unresolved_place_names"] == ["Eastleigh Section 3"]
    assert result.acquisition["licence"] == "Open Database License (ODbL) 1.0"
    assert result.acquisition["raw_response_sha256"]
    assert b"Eastleigh Section 3" in result.raw_response


def test_discovery_deduplicates_names_and_rejects_invalid_coordinates():
    response = [
        {"osm_type": "node", "osm_id": 1, "lon": "999", "lat": "0"},
        {"osm_type": "node", "osm_id": 2, "lon": "36.8", "lat": "-1.3"},
    ]
    calls = []
    result = discover_named_places(
        ["Kikuyu", " kikuyu "],
        transport=lambda url, timeout, agent: calls.append(url) or json.dumps(response).encode(),
        sleep=lambda _: None,
    )
    assert len(calls) == 1
    assert len(result.feature_collection["features"]) == 1


def test_discovery_fails_closed_on_provider_errors_and_bad_responses():
    with pytest.raises(NominatimAcquisitionError):
        discover_named_places(["Kikuyu"], transport=lambda *_: b"<html>error</html>")
    with pytest.raises(NominatimAcquisitionError):
        discover_named_places(["Kikuyu"], transport=lambda *_: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(ValueError):
        discover_named_places(["Kikuyu"], country_codes="not-a-country-code", transport=lambda *_: b"[]")
    with pytest.raises(ValueError):
        discover_named_places(["Kikuyu"], min_request_interval=0.2, transport=lambda *_: b"[]")
