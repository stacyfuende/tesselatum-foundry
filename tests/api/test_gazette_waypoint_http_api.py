from __future__ import annotations

import json
import urllib.error
import urllib.request

from tests.api.test_network_route_api import TOKEN, start_server


def post_instruction_reconstruction(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/waypoints/instructions/reconstruct",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def ordered_network():
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "road-a",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.8, -1.3], [36.81, -1.3]],
                },
                "properties": {"name": "Alpha Road"},
            },
            {
                "type": "Feature",
                "id": "connector",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.81, -1.3], [36.82, -1.3]],
                },
                "properties": {},
            },
            {
                "type": "Feature",
                "id": "road-b",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.82, -1.3], [36.83, -1.3]],
                },
                "properties": {"name": "Beta Road"},
            },
        ],
    }


def ordered_parsed_route():
    return {
        "route": {
            "route_id": "GN16879-test",
            "direction": "outbound",
            "instruction_anchors": [
                {
                    "sequence": 0,
                    "source_id": "gazette-junction-a",
                    "coordinates": [36.805, -1.30001],
                    "approved": True,
                    "max_snap_distance_m": 20,
                    "road_instruction_sequence": 0,
                },
                {
                    "sequence": 1,
                    "source_id": "gazette-junction-b",
                    "coordinates": [36.825, -1.30001],
                    "approved": True,
                    "max_snap_distance_m": 20,
                    "road_instruction_sequence": 1,
                },
            ],
        },
        "directions": [
            {
                "direction": "outbound",
                "instructions": [
                    {
                        "sequence": 0,
                        "instruction_type": "road",
                        "source_text": "Alpha Road",
                        "resolution_status": "matched",
                        "matches": [{"feature_id": "road-a"}],
                    },
                    {
                        "sequence": 1,
                        "instruction_type": "road",
                        "source_text": "Beta Road",
                        "resolution_status": "matched",
                        "matches": [{"feature_id": "road-b"}],
                    },
                ],
            }
        ],
    }


def test_authenticated_http_endpoint_reconstructs_ordered_gazette_stages(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_instruction_reconstruction(
            base_url,
            {"parsed_route": ordered_parsed_route(), "network": ordered_network()},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "ordered_gazette_waypoint_segments_candidate_needs_review"
    segment = result["segments"][0]
    assert segment["road_instruction_sequences"] == [0, 1]
    assert segment["ordered_source_feature_ids"] == ["road-a", "connector", "road-b"]
    assert segment["connector_source_feature_ids"] == ["connector"]
    assert segment["from_source_id"] == "gazette-junction-a"
    assert segment["to_source_id"] == "gazette-junction-b"
    assert result["geometry_is_operationally_verified"] is False


def test_instruction_http_endpoint_fails_closed_for_unresolved_road_stage(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    parsed = ordered_parsed_route()
    parsed["directions"][0]["instructions"][1]["resolution_status"] = "unresolved"
    parsed["directions"][0]["instructions"][1]["matches"] = []
    try:
        status, result = post_instruction_reconstruction(
            base_url, {"parsed_route": parsed, "network": ordered_network()}
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "incomplete_ordered_gazette_waypoint_segments"
    assert result["segments"][0]["status"] == "blocked_by_unresolved_road_instruction"
    assert result["segments"][0]["geometry"] is None
    assert result["candidate_geometry"]["features"] == []


def test_instruction_http_endpoint_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_instruction_reconstruction(
            base_url,
            {"parsed_route": ordered_parsed_route(), "network": ordered_network()},
            token="invalid",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 401
    assert result["error"]["code"] == "unauthorized"
