from __future__ import annotations

import pytest

from tessellatum_foundry.planning.gazette_route import parse_gazette_route
from tessellatum_foundry.planning.place_review import (
    build_place_review_queue,
    place_review_readiness,
    record_place_candidate_decision,
)

SOURCE = {
    "publication": "Kenya Gazette Vol. CXXVI—No. 226",
    "notice_number": "16879",
    "publication_date": "2024-12-20",
    "page": "6279",
}
ROUTE = {
    "route_id": "GN16879-01",
    "origin": "Kikuyu Town",
    "destination": "Eastleigh Section 3",
}
ARTIFACT = {
    "artifact_id": "places-001",
    "version": "1.0.0",
    "checksum": "sha256:abc123",
    "artifact_role": "place_gazetteer",
    "crs": {"authority": "EPSG", "code": 4326},
}
GAZETTEER = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "id": "place-kikuyu",
            "geometry": {"type": "Point", "coordinates": [36.666, -1.245]},
            "properties": {
                "name": "Kikuyu Town",
                "aliases": ["Kikuyu"],
                "source": "County gazetteer",
                "source_version": "2026-01",
                "licence": "CC-BY-4.0",
                "feature_type": "town",
            },
        },
        {
            "type": "Feature",
            "id": "place-gpo",
            "geometry": {"type": "Point", "coordinates": [36.821, -1.286]},
            "properties": {
                "name": "GPO",
                "source": "County gazetteer",
                "source_version": "2026-01",
                "licence": "CC-BY-4.0",
            },
        },
        {
            "type": "Feature",
            "id": "place-gpo-2",
            "geometry": {"type": "Point", "coordinates": [36.825, -1.289]},
            "properties": {"name": "GPO"},
        },
    ],
}


def _parsed():
    return parse_gazette_route(
        source=SOURCE,
        route=ROUTE,
        outbound_text="Kikuyu Road, GPO, Ngong Road",
        return_text="GPO, Ambassadeur, Ronald Ngala Street, OTC",
    )


def test_place_queue_preserves_source_candidates_and_never_promotes_anchors():
    queue = build_place_review_queue(
        _parsed(), GAZETTEER, gazetteer_artifact=ARTIFACT
    )
    origin = next(item for item in queue["entries"] if item["entry_id"] == "terminal-origin")
    assert origin["status"] == "pending_review"
    assert origin["candidates"][0]["source_id"] == "place-kikuyu"
    assert origin["candidates"][0]["gazetteer_artifact"]["checksum"] == "sha256:abc123"
    assert queue["geometry_constraint_status"] == "requires_explicit_anchor_approval"
    assert queue["route_approval_status"] == "not_approved"
    assert "origin_anchor" not in queue


def test_place_queue_keeps_ambiguous_and_unmatched_instructions_unresolved():
    queue = build_place_review_queue(
        _parsed(), GAZETTEER, gazetteer_artifact=ARTIFACT
    )
    outbound_gpo = next(
        item for item in queue["entries"]
        if item["entry_id"] == "outbound-0001"
    )
    return_ambassadeur = next(
        item for item in queue["entries"]
        if item["entry_id"] == "return-0001"
    )
    assert outbound_gpo["status"] == "pending_review"
    assert {item["source_id"] for item in outbound_gpo["candidates"]} == {
        "place-gpo", "place-gpo-2"
    }
    assert return_ambassadeur["status"] == "unresolved"
    readiness = place_review_readiness(queue)
    assert "return-0001" in readiness["unresolved_entry_ids"]
    assert readiness["ready_for_geometry_constraints"] is False


def test_explicit_place_decision_is_audited_but_does_not_enable_geometry():
    queue = build_place_review_queue(
        _parsed(), GAZETTEER, gazetteer_artifact=ARTIFACT
    )
    updated = record_place_candidate_decision(
        queue,
        entry_id="terminal-origin",
        source_id="place-kikuyu",
        decision="select",
        reviewer="analyst-1",
        reviewed_at="2026-12-13T10:00:00Z",
        rationale="Matches the named Gazette terminal.",
    )
    entry = next(item for item in updated["entries"] if item["entry_id"] == "terminal-origin")
    assert entry["selected_source_id"] == "place-kikuyu"
    assert entry["candidates"][0]["review"]["reviewer"] == "analyst-1"
    readiness = place_review_readiness(updated)
    assert readiness["selected_entry_ids"] == ["terminal-origin"]
    assert readiness["ready_for_geometry_constraints"] is False
    assert readiness["route_approval_status"] == "not_approved"


def test_place_queue_requires_artifact_lineage_and_wgs84():
    with pytest.raises(ValueError, match="artifact_id, version and checksum"):
        build_place_review_queue(
            _parsed(), GAZETTEER,
            gazetteer_artifact={"artifact_id": "x", "version": "1.0.0"},
        )
    invalid = {**ARTIFACT, "crs": {"authority": "EPSG", "code": 3857}}
    with pytest.raises(ValueError, match="WGS84"):
        build_place_review_queue(_parsed(), GAZETTEER, gazetteer_artifact=invalid)


def test_place_decision_rejects_unoffered_candidate():
    queue = build_place_review_queue(
        _parsed(), GAZETTEER, gazetteer_artifact=ARTIFACT
    )
    with pytest.raises(ValueError, match="not a candidate"):
        record_place_candidate_decision(
            queue,
            entry_id="terminal-origin",
            source_id="invented-place",
            decision="select",
            reviewer="analyst-1",
            reviewed_at="2026-12-13T10:00:00Z",
            rationale="No source evidence.",
        )


def test_place_anchor_requires_a_separate_explicit_approval():
    queue = build_place_review_queue(
        _parsed(), GAZETTEER, gazetteer_artifact=ARTIFACT
    )
    with pytest.raises(ValueError, match="Select this place identity"):
        record_place_candidate_decision(
            queue, entry_id="terminal-origin", source_id="place-kikuyu",
            decision="approve_anchor", reviewer="analyst-1",
            reviewed_at="2026-12-13T10:00:00Z", rationale="Anchor review.",
        )
    selected = record_place_candidate_decision(
        queue, entry_id="terminal-origin", source_id="place-kikuyu",
        decision="select", reviewer="analyst-1",
        reviewed_at="2026-12-13T10:00:00Z", rationale="Identity confirmed.",
    )
    approved = record_place_candidate_decision(
        selected, entry_id="terminal-origin", source_id="place-kikuyu",
        decision="approve_anchor", reviewer="analyst-1",
        reviewed_at="2026-12-13T10:05:00Z", rationale="Point is suitable as terminal anchor.",
        max_snap_distance_m=35,
    )
    readiness = place_review_readiness(approved)
    assert readiness["approved_anchor_entry_ids"] == ["terminal-origin"]
    assert readiness["unapproved_anchor_entry_ids"] == []
    assert readiness["ready_for_geometry_constraints"] is False
    candidate = approved["entries"][0]["candidates"][0]
    assert candidate["anchor_approved"] is True
    assert candidate["max_snap_distance_m"] == 35.0
    assert approved["geometry_constraint_status"] == "requires_explicit_anchor_approval"
    rejected = record_place_candidate_decision(
        approved, entry_id="terminal-origin", source_id="place-kikuyu",
        decision="reject", reviewer="analyst-1",
        reviewed_at="2026-12-13T10:10:00Z", rationale="New evidence invalidated the anchor.",
    )
    assert rejected["entries"][0]["selected_source_id"] is None
    assert rejected["entries"][0]["candidates"][0]["anchor_approved"] is False


def test_intermediate_place_anchor_is_recorded_as_an_ordered_geometry_constraint():
    queue = build_place_review_queue(
        _parsed(), GAZETTEER, gazetteer_artifact=ARTIFACT
    )
    selected = record_place_candidate_decision(
        queue, entry_id="outbound-0001", source_id="place-gpo",
        decision="select", reviewer="analyst-1",
        reviewed_at="2026-12-13T10:00:00Z", rationale="GPO identity confirmed.",
    )
    approved = record_place_candidate_decision(
        selected, entry_id="outbound-0001", source_id="place-gpo",
        decision="approve_anchor", reviewer="analyst-1",
        reviewed_at="2026-12-13T10:05:00Z", rationale="Intermediate anchor approved.",
    )
    readiness = place_review_readiness(approved)
    assert readiness["ready_for_geometry_constraints"] is False
    assert readiness["approved_intermediate_anchor_entry_ids"] == ["outbound-0001"]
    assert readiness["unsupported_intermediate_anchor_entry_ids"] == []
    assert readiness["geometry_constraint_status"] == "requires_explicit_anchor_approval"
