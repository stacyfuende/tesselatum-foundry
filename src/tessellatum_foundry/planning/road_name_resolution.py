"""Evidence-conservative exact-name matching for Gazette road instructions.

This module proposes source-feature candidates only. It does not geocode,
snap, infer connectivity, or approve a route instruction.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

_NAME_FIELDS = ("name", "name:en", "official_name", "alt_name", "ref")


def normalize_road_name(value: str) -> str:
    """Normalize Unicode, case, punctuation and whitespace for exact matching."""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    characters = [character if character.isalnum() else " " for character in normalized]
    return " ".join("".join(characters).split())


def _source_id(feature: dict[str, Any], properties: dict[str, Any]) -> str | None:
    value = feature.get("id")
    if value is None:
        value = properties.get("@id", properties.get("osm_way_id", properties.get("osm_id")))
    if value is None or isinstance(value, bool) or not str(value).strip():
        return None
    return str(value).strip()


def resolve_road_instruction_name(
    instruction: str,
    features: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return exact normalized name candidates without selecting or approving one.

    A unique candidate is still only a candidate. Multiple source features remain
    ambiguous, and a feature without a stable source ID cannot be resolved.
    """
    if not isinstance(instruction, str) or not instruction.strip():
        raise ValueError("instruction must be a non-empty string.")
    if not isinstance(features, list):
        raise ValueError("features must be a list.")

    normalized_instruction = normalize_road_name(instruction)
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str | None, str, str]] = set()

    for index, feature in enumerate(features):
        if not isinstance(feature, dict):
            continue
        properties = feature.get("properties")
        if not isinstance(properties, dict):
            continue
        source_id = _source_id(feature, properties)
        for field in _NAME_FIELDS:
            raw_value = properties.get(field)
            if not isinstance(raw_value, str) or not raw_value.strip():
                continue
            if normalize_road_name(raw_value) != normalized_instruction:
                continue
            candidate_key = (source_id, field, raw_value)
            if candidate_key in seen:
                continue
            seen.add(candidate_key)
            candidates.append({
                "feature_index": index,
                "source_id": source_id,
                "matched_field": field,
                "matched_value": raw_value,
            })

    if not candidates:
        status = "unresolved"
        reason = "no_exact_name_match"
    elif len(candidates) > 1:
        status = "ambiguous"
        reason = "multiple_exact_name_candidates"
    elif candidates[0]["source_id"] is None:
        status = "unresolved"
        reason = "candidate_missing_stable_source_id"
    else:
        status = "candidate"
        reason = "single_exact_name_candidate_requires_analyst_approval"

    return {
        "instruction": instruction,
        "normalized_instruction": normalized_instruction,
        "status": status,
        "reason": reason,
        "candidates": candidates,
        "approved": False,
        "limitations": [
            "Exact normalized name matching does not establish geographic identity.",
            "A candidate is not an approved road reference or coordinate anchor.",
            "No fuzzy, phonetic, abbreviation, connectivity, or spatial matching is performed.",
        ],
    }
