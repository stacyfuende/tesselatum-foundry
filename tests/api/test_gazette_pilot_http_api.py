from __future__ import annotations

import json
from pathlib import Path

from tests.api.test_network_route_api import TOKEN, post_gazette, start_server


FIXTURE = (
    Path(__file__).parents[1]
    / "fixtures"
    / "gazette_routes"
    / "notice-16879-pilot-routes.json"
)


def test_notice_16879_pilot_routes_parse_through_authenticated_http_api(tmp_path):
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    server, thread, base_url = start_server(tmp_path)
    try:
        for route in fixture["pilot_routes"]:
            payload = {
                "source": fixture["source"],
                "route": {
                    "route_id": route["route_id"],
                    "origin": route["start"],
                    "destination": route["end"],
                },
                "outbound_text": route["outbound_text"],
                "return_text": route["return_text"],
            }
            status, result = post_gazette(base_url, payload)

            assert status == 200
            assert result["status"] == "parsed_needs_review"
            assert result["source"]["notice_number"] == "16879"
            assert result["route"]["route_id"] == route["route_id"]
            assert [direction["direction"] for direction in result["directions"]] == [
                "outbound",
                "return",
            ]
            assert result["directions"][0]["source_text"] == route["outbound_text"]
            assert result["directions"][1]["source_text"] == route["return_text"]
            assert all(
                instruction.get("resolution_status") == "unresolved"
                for direction in result["directions"]
                for instruction in direction["instructions"]
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_notice_16879_route_two_http_return_does_not_inherit_outbound_stages(tmp_path):
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    route = next(
        item for item in fixture["pilot_routes"] if item["route_id"] == "GN16879-02"
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_gazette(
            base_url,
            {
                "source": fixture["source"],
                "route": {
                    "route_id": route["route_id"],
                    "origin": route["start"],
                    "destination": route["end"],
                },
                "outbound_text": route["outbound_text"],
                "return_text": route["return_text"],
            },
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    outbound = result["directions"][0]["instructions"]
    returning = result["directions"][1]["instructions"]
    assert [item["source_text"] for item in returning] == [
        "GPO",
        "Ambassadeur",
        "Ronald Ngala Street",
        "OTC.",
    ]
    return_texts = {item["source_text"] for item in returning}
    outbound_only = {
        item["source_text"] for item in outbound
    } - return_texts
    assert outbound_only
    assert not any(
        item["source_text"] in outbound_only for item in returning
    )
