from __future__ import annotations

import json

import pytest

from tessellatum_foundry.capabilities.network_route import (
    NetworkRouteProviderError,
    OpenRouteServiceAdapter,
)

STOPS = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "id": "A", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}},
        {"type": "Feature", "id": "B", "geometry": {"type": "Point", "coordinates": [36.9, -1.2]}},
        {"type": "Feature", "id": "C", "geometry": {"type": "Point", "coordinates": [37.0, -1.1]}},
    ],
}


def response(profile="driving-car", preference="fastest"):
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [[36.8, -1.3], [36.85, -1.25], [36.9, -1.2], [37.0, -1.1]],
            },
            "properties": {
                "extras": {"osmid": {"values": [[0, 1, 12345], [1, 3, 67890]]}},
                "segments": [
                    {"distance": 15000, "duration": 1800},
                    {"distance": 16000, "duration": 1900},
                ]
            },
        }],
        "metadata": {
            "query": {"id": "provider-request-123", "profile": profile, "preference": preference},
            "engine": {
                "version": "9.0.0",
                "build_date": "2026-11-01T00:00:00Z",
                "graph_date": "2026-12-10T00:00:00Z",
            },
            "attribution": "openrouteservice.org",
            "timestamp": 1794000000000,
        },
    }


def test_adapter_maps_profiles_objective_and_normalizes_legs():
    captured = {}

    def transport(url, headers, body, timeout):
        captured.update(url=url, headers=headers, payload=json.loads(body), timeout=timeout)
        return response(profile="cycling-regular", preference="shortest")

    result = OpenRouteServiceAdapter(api_key="secret", transport=transport).route(
        input_stops=STOPS,
        parameters={"travel_profile": "bicycle", "objective": "shortest"},
        request_id="foundry-run-1",
    )
    assert captured["url"] == "https://api.heigit.org/openrouteservice/v2/directions/cycling-regular/geojson"
    assert captured["headers"]["Authorization"] == "secret"
    assert captured["payload"]["preference"] == "shortest"
    assert captured["payload"]["instructions"] is True
    assert captured["payload"]["extra_info"] == ["osmid"]
    assert result.provenance["osm_way_ids"] == [12345, 67890]
    assert result.provenance["osm_way_id_count"] == 2
    assert result.legs["legs"][1]["from_stop_id"] == "B"
    assert result.legs["legs"][1]["distance_m"] == 16000
    assert result.provenance["foundry_run_id"] == "foundry-run-1"
    assert result.provenance["provider_response_request_id"] == "provider-request-123"
    assert result.provenance["provider_graph_date"] == "2026-12-10T00:00:00Z"


def test_adapter_closes_round_trip_without_reordering_stops():
    captured = {}

    def transport(url, headers, body, timeout):
        captured["payload"] = json.loads(body)
        payload = response()
        payload["features"][0]["geometry"]["coordinates"] = [
            [36.8, -1.3], [36.9, -1.2], [36.8, -1.3]
        ]
        return payload

    result = OpenRouteServiceAdapter(api_key="secret", transport=transport).route(
        input_stops={"type": "FeatureCollection", "features": STOPS["features"][:2]},
        parameters={"round_trip": True},
    )
    assert captured["payload"]["coordinates"][-1] == captured["payload"]["coordinates"][0]
    assert result.legs["legs"][-1]["from_stop_id"] == "B"
    assert result.legs["legs"][-1]["to_stop_id"] == "A"


def test_adapter_rejects_non_object_provider_response():
    def transport(url, headers, body, timeout):
        return ["not", "an", "object"]

    with pytest.raises(NetworkRouteProviderError, match="JSON object"):
        OpenRouteServiceAdapter(api_key="secret", transport=transport).route(
            input_stops=STOPS, parameters={}
        )


def test_adapter_rejects_partial_provider_responses():
    def transport(url, headers, body, timeout):
        payload = response()
        payload["features"][0]["properties"]["segments"].pop()
        return payload

    with pytest.raises(NetworkRouteProviderError, match="expected 2, received 1"):
        OpenRouteServiceAdapter(api_key="secret", transport=transport).route(
            input_stops=STOPS, parameters={}
        )


def test_adapter_rejects_duplicate_stop_ids_before_network_call():
    changed = {"type": "FeatureCollection", "features": [*STOPS["features"]]}
    changed["features"][1]["id"] = "A"
    called = False

    def transport(url, headers, body, timeout):
        nonlocal called
        called = True
        return response()

    with pytest.raises(NetworkRouteProviderError, match="unique"):
        OpenRouteServiceAdapter(api_key="secret", transport=transport).route(
            input_stops=changed, parameters={}
        )
    assert not called


def test_adapter_requires_secret_and_https_endpoint():
    with pytest.raises(ValueError):
        OpenRouteServiceAdapter(api_key=" ")
    with pytest.raises(ValueError):
        OpenRouteServiceAdapter(api_key="secret", base_url="http://example.com")
    with pytest.raises(ValueError):
        OpenRouteServiceAdapter(api_key="secret", base_url="https://api.openrouteservice.org")
    with pytest.raises(ValueError):
        OpenRouteServiceAdapter(api_key="secret", base_url="https://api.heigit.org:8443/openrouteservice")
    with pytest.raises(ValueError):
        OpenRouteServiceAdapter(
            api_key="secret", base_url="https://user:pass@example.com"
        )
    with pytest.raises(ValueError):
        OpenRouteServiceAdapter(
            api_key="secret", base_url="https://api.heigit.org/openrouteservice?redirect=https://other.example"
        )
