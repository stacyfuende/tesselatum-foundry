from __future__ import annotations

import pytest

from tessellatum_foundry.planning.network_design import (
    NetworkDesignError,
    design_candidate_corridors,
)


def request():
    return {
        "stops": [
            {"stop_id": "A", "name": "Terminal A"},
            {"stop_id": "B", "name": "Central"},
            {"stop_id": "C", "name": "Market"},
            {"stop_id": "D", "name": "Terminal D"},
            {"stop_id": "X", "name": "Alternative"},
        ],
        "links": [
            {"from_stop_id": "A", "to_stop_id": "B", "cost_m": 1000},
            {"from_stop_id": "B", "to_stop_id": "C", "cost_m": 700},
            {"from_stop_id": "C", "to_stop_id": "D", "cost_m": 900},
            {"from_stop_id": "A", "to_stop_id": "X", "cost_m": 400},
            {"from_stop_id": "X", "to_stop_id": "D", "cost_m": 4000},
        ],
        "terminal_pairs": [
            {"origin_stop_id": "A", "destination_stop_id": "D"},
        ],
    }


def test_assembles_lowest_cost_candidate_in_stable_stop_order():
    result = design_candidate_corridors(request())
    candidate = result["candidates"][0]
    assert result["status"] == "completed"
    assert candidate["stop_ids"] == ["A", "B", "C", "D"]
    assert candidate["cost_m"] == 2600
    assert candidate["rank"] == 1


def test_required_stops_cannot_be_skipped_or_visited_out_of_order():
    payload = request()
    payload["required_stop_ids"] = ["C", "B"]
    result = design_candidate_corridors(payload)
    assert result["candidates"][0]["status"] == "unroutable"
    assert result["candidates"][0]["failed_segment"] == {
        "from_stop_id": "A", "to_stop_id": "C"
    }


def test_prohibited_links_remove_connections_in_both_directions():
    payload = request()
    payload["prohibited_links"] = [{"from_stop_id": "B", "to_stop_id": "C"}]
    result = design_candidate_corridors(payload)
    assert result["candidates"][0]["stop_ids"] == ["A", "X", "D"]


def test_one_way_links_are_not_traversable_in_reverse():
    payload = request()
    payload["links"] = [{"from_stop_id": "B", "to_stop_id": "A", "cost_m": 10, "one_way": True}]
    payload["terminal_pairs"] = [{"origin_stop_id": "A", "destination_stop_id": "B"}]
    result = design_candidate_corridors(payload)
    assert result["status"] == "no_candidate"
    assert result["candidates"][0]["status"] == "unroutable"


def test_unconnected_terminal_pair_is_reported_not_fabricated():
    payload = request()
    payload["links"] = [{"from_stop_id": "A", "to_stop_id": "B", "cost_m": 1}]
    result = design_candidate_corridors(payload)
    assert result["candidates"][0]["status"] == "unroutable"
    assert result["candidates"][0]["failed_segment"] == {
        "from_stop_id": "A", "to_stop_id": "D"
    }


@pytest.mark.parametrize("bad_cost", [0, -1, float("inf"), True, "100"])
def test_rejects_invalid_link_costs(bad_cost):
    payload = request()
    payload["links"][0]["cost_m"] = bad_cost
    with pytest.raises(NetworkDesignError):
        design_candidate_corridors(payload)


def test_rejects_unknown_required_stops_and_duplicate_ids():
    payload = request()
    payload["required_stop_ids"] = ["missing"]
    with pytest.raises(NetworkDesignError):
        design_candidate_corridors(payload)
    payload = request()
    payload["stops"].append({"stop_id": "A"})
    with pytest.raises(NetworkDesignError):
        design_candidate_corridors(payload)
