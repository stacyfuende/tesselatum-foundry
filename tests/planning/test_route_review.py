from __future__ import annotations

import pytest

from tessellatum_foundry.planning.route_review import (
    build_route_review_queue,
    record_candidate_decision,
    route_review_readiness,
)


def _queue():
    return build_route_review_queue("GN16879-01", "outbound", [
        {"instruction_id": "0001", "instruction": "Kikuyu Road", "status": "ambiguous",
         "candidates": [
             {"source_id": "way/10", "matched_aliases": [{"field": "name", "value": "Kikuyu Road"}]},
             {"source_id": "way/11", "matched_aliases": [{"field": "alt_name", "value": "Kikuyu Road"}]},
         ]},
        {"instruction_id": "0002", "instruction": "Thika Road", "status": "candidate",
         "candidates": [{"source_id": "way/20", "matched_aliases": []}]},
    ])


def _decide(queue, instruction_id, source_id, decision="select"):
    return record_candidate_decision(
        queue, instruction_id=instruction_id, source_id=source_id, decision=decision,
        reviewer="analyst-1", reviewed_at="2026-12-12T12:00:00Z",
        rationale="Verified against the Gazette instruction and map context.",
    )


def test_queue_preserves_order_candidates_and_never_auto_approves():
    queue = _queue()
    assert [item["sequence"] for item in queue["instructions"]] == [0, 1]
    assert queue["instructions"][0]["status"] == "pending_review"
    assert queue["instructions"][0]["selected_source_id"] is None
    assert route_review_readiness(queue)["ready_for_network_reconstruction"] is False


def test_explicit_decisions_make_instruction_selection_ready_but_not_route_approved():
    queue = _queue()
    queue = _decide(queue, "0001", "way/11")
    queue = _decide(queue, "0002", "way/20")
    readiness = route_review_readiness(queue)
    assert readiness["ready_for_network_reconstruction"] is True
    assert readiness["network_validation_status"] == "not_run"
    assert readiness["route_approval_status"] == "not_approved"


def test_selection_is_exclusive_and_rejecting_candidate_does_not_select_another():
    queue = _queue()
    queue = _decide(queue, "0001", "way/10")
    queue = _decide(queue, "0001", "way/11")
    instruction = queue["instructions"][0]
    assert instruction["selected_source_id"] == "way/11"
    assert instruction["candidates"][0]["decision"] == "pending"
    assert instruction["candidates"][1]["decision"] == "select"


def test_needs_more_evidence_blocks_reconstruction_readiness():
    queue = _queue()
    queue = _decide(queue, "0001", "way/10", "needs_more_evidence")
    assert route_review_readiness(queue)["ready_for_network_reconstruction"] is False


def test_unknown_candidate_and_invalid_decisions_are_rejected():
    with pytest.raises(ValueError):
        _decide(_queue(), "0001", "way/999")
    with pytest.raises(ValueError):
        _decide(_queue(), "0001", "way/10", "auto_approve")


def test_return_and_outbound_are_distinct_workflows():
    with pytest.raises(ValueError):
        build_route_review_queue("GN16879-01", "both", [
            {"instruction": "Road", "candidates": []}
        ])



def test_rejecting_selected_candidate_clears_selection_and_blocks_readiness():
    queue = _decide(_queue(), "0001", "way/10")
    queue = _decide(queue, "0001", "way/10", "reject")
    instruction = queue["instructions"][0]
    assert instruction["selected_source_id"] is None
    assert instruction["status"] == "pending_review"
    assert route_review_readiness(queue)["ready_for_network_reconstruction"] is False
