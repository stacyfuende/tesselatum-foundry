from __future__ import annotations

import pytest

from tessellatum_foundry.planning.road_name_resolution import (
    normalize_road_name,
    resolve_road_instruction_name,
)


def test_normalization_only_changes_unicode_case_punctuation_and_spacing():
    assert normalize_road_name("  RONALD-NGALA   STREET. ") == "ronald ngala street"


def test_single_exact_candidate_is_not_approved_or_geocoded():
    features = [
        {
            "type": "Feature",
            "id": "way/100",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
            "properties": {"name": "Ronald Ngala Street"},
        }
    ]

    result = resolve_road_instruction_name("RONALD-NGALA STREET", features)

    assert result["status"] == "candidate"
    assert result["candidates"] == [{
        "feature_index": 0,
        "source_id": "way/100",
        "matched_aliases": [{"field": "name", "value": "Ronald Ngala Street"}],
    }]
    assert result["approved"] is False
    assert "coordinate" not in result


def test_multiple_matching_aliases_on_one_feature_remain_one_candidate():
    features = [{
        "type": "Feature",
        "id": "way/100",
        "properties": {
            "name": "OTC Road",
            "name:en": "OTC Road",
            "alt_name": "OTC Road",
        },
    }]

    result = resolve_road_instruction_name("OTC Road", features)

    assert result["status"] == "candidate"
    assert len(result["candidates"]) == 1
    assert len(result["candidates"][0]["matched_aliases"]) == 3


def test_multiple_exact_feature_candidates_remain_ambiguous():
    features = [
        {"type": "Feature", "id": "way/1", "properties": {"name": "OTC Road"}},
        {"type": "Feature", "id": "way/2", "properties": {"alt_name": "OTC Road"}},
    ]

    result = resolve_road_instruction_name("OTC Road", features)

    assert result["status"] == "ambiguous"
    assert {item["source_id"] for item in result["candidates"]} == {"way/1", "way/2"}
    assert result["approved"] is False


def test_missing_name_and_missing_stable_id_fail_closed():
    no_match = resolve_road_instruction_name("Unknown Road", [])
    no_id = resolve_road_instruction_name(
        "Unknown Road",
        [{"type": "Feature", "properties": {"name": "Unknown Road"}}],
    )

    assert no_match["status"] == "unresolved"
    assert no_match["reason"] == "no_exact_name_match"
    assert no_id["status"] == "unresolved"
    assert no_id["reason"] == "candidate_missing_stable_source_id"


def test_invalid_inputs_are_rejected():
    with pytest.raises(ValueError):
        resolve_road_instruction_name(" ", [])
    with pytest.raises(ValueError):
        resolve_road_instruction_name("Road", {})
