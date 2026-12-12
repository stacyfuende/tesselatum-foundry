from __future__ import annotations

import json
from pathlib import Path

from tessellatum_foundry.planning.gazette_route import parse_gazette_route


FIXTURE = (
    Path(__file__).parents[1]
    / "fixtures"
    / "gazette_routes"
    / "notice-16879-pilot-routes.json"
)


def test_notice_16879_pilot_routes_parse_without_changing_source_text():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    source = fixture["source"]

    assert source["notice_number"] == "16879"
    assert source["publication_date"] == "2024-12-20"

    for route in fixture["pilot_routes"]:
        parsed = parse_gazette_route(
            source={
                "publication": "Kenya Gazette Vol. CXXVI No. 226",
                "notice_number": source["notice_number"],
                "publication_date": source["publication_date"],
            },
            route={
                "route_id": route["route_id"],
                "origin": route["start"],
                "destination": route["end"],
            },
            outbound_text=route["outbound_text"],
            return_text=route["return_text"],
        )

        assert parsed["status"] == "parsed_needs_review"
        assert parsed["source"]["notice_number"] == "16879"
        assert len(parsed["directions"]) == 2
        outbound, returning = parsed["directions"]
        assert outbound["direction"] == "outbound"
        assert returning["direction"] == "return"
        assert outbound["source_text"] == route["outbound_text"]
        assert returning["source_text"] == route["return_text"]
        assert [item["sequence"] for item in outbound["instructions"]] == list(
            range(len(outbound["instructions"]))
        )
        assert [item["sequence"] for item in returning["instructions"]] == list(
            range(len(returning["instructions"]))
        )
        assert all(item["resolution_status"] == "unresolved" for item in (
            outbound["instructions"] + returning["instructions"]
        ))
        assert parsed["limitations"]


def test_notice_16879_route_two_return_is_not_inferred_from_outbound():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    route = next(item for item in fixture["pilot_routes"] if item["route_id"] == "GN16879-02")

    parsed = parse_gazette_route(
        source={
            "publication": "Kenya Gazette Vol. CXXVI No. 226",
            "notice_number": fixture["source"]["notice_number"],
            "publication_date": fixture["source"]["publication_date"],
        },
        route={
            "route_id": route["route_id"],
            "origin": route["start"],
            "destination": route["end"],
        },
        outbound_text=route["outbound_text"],
        return_text=route["return_text"],
    )

    outbound, returning = parsed["directions"]
    assert len(returning["instructions"]) == 4
    assert len(outbound["instructions"]) > len(returning["instructions"])
    assert [item["source_text"] for item in returning["instructions"]] == [
        "GPO",
        "Ambassadeur",
        "Ronald Ngala Street",
        "OTC.",
    ]
    assert all(item["source_text"] not in {
        "Komarock Road",
        "Kariobangi South",
        "Mumias South Road",
        "Buruburu",
        "Jogoo Road",
        "Makadara",
        "City Stadium",
        "Landhies Road",
        "St. Peter's Church",
        "Tusker",
        "Ngala Street",
        "Moi Avenue",
        "Kimathi Street",
        "Kenyatta Avenue",
        "Ngong Road",
        "Community",
        "KMTC",
        "Ring Road Kilimani",
        "Kibera Drive",
    } for item in returning["instructions"])
