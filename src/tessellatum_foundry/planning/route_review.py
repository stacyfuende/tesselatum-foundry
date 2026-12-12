"""Human-in-the-loop review contracts for reconstructed route instructions.

Candidate generation is automated; selecting source features remains an explicit
analyst decision. This module does not create geometry or certify legal access.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any


_DECISIONS = {"select", "reject", "needs_more_evidence"}


def build_route_review_queue(
    route_id: str,
    direction: str,
    instruction_resolutions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a stable review queue from ordered Gazette instruction resolutions."""
    if not isinstance(route_id, str) or not route_id.strip():
        raise ValueError("route_id must be a non-empty string.")
    if direction not in {"outbound", "return"}:
        raise ValueError("direction must be 'outbound' or 'return'.")
    if not isinstance(instruction_resolutions, list) or not instruction_resolutions:
        raise ValueError("instruction_resolutions must be a non-empty list.")

    instructions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for sequence, resolution in enumerate(instruction_resolutions):
        if not isinstance(resolution, dict):
            raise ValueError(f"instruction resolution {sequence} must be an object.")
        instruction = resolution.get("instruction")
        instruction_id = resolution.get("instruction_id", f"{sequence:04d}")
        candidates = resolution.get("candidates", [])
        if not isinstance(instruction, str) or not instruction.strip():
            raise ValueError(f"instruction resolution {sequence} has no instruction text.")
        if not isinstance(instruction_id, str) or not instruction_id.strip():
            raise ValueError(f"instruction resolution {sequence} has an invalid instruction_id.")
        if instruction_id in seen_ids:
            raise ValueError(f"duplicate instruction_id: {instruction_id}")
        if not isinstance(candidates, list):
            raise ValueError(f"candidates for {instruction_id} must be a list.")
        seen_ids.add(instruction_id)
        normalized_candidates = []
        candidate_ids: set[str] = set()
        for candidate in candidates:
            if not isinstance(candidate, dict):
                raise ValueError(f"candidate for {instruction_id} must be an object.")
            source_id = candidate.get("source_id")
            if not isinstance(source_id, str) or not source_id.strip():
                continue
            if source_id in candidate_ids:
                continue
            candidate_ids.add(source_id)
            normalized_candidates.append({
                "source_id": source_id,
                "matched_aliases": deepcopy(candidate.get("matched_aliases", [])),
                "decision": "pending",
                "review": None,
            })
        instructions.append({
            "instruction_id": instruction_id,
            "sequence": sequence,
            "source_text": instruction,
            "resolution_status": resolution.get("status", "unresolved"),
            "candidates": normalized_candidates,
            "status": "pending_review" if normalized_candidates else "unresolved",
            "selected_source_id": None,
        })

    return {
        "workflow": "gazette-route-reconstruction-review",
        "workflow_version": "1.0.0",
        "route_id": route_id,
        "direction": direction,
        "status": "review_required",
        "instructions": instructions,
        "limitations": [
            "Candidate matches are not approved road identities until explicitly selected by a reviewer.",
            "Selecting a feature does not establish route connectivity, legal access, or operational bus suitability.",
            "Missing instructions are not inferred from the opposite direction.",
            "Geometry generation and independent network validation are separate workflow stages.",
        ],
    }


def record_candidate_decision(
    queue: dict[str, Any],
    *,
    instruction_id: str,
    source_id: str,
    decision: str,
    reviewer: str,
    reviewed_at: str,
    rationale: str,
) -> dict[str, Any]:
    """Return a copied queue with one explicit, attributable analyst decision."""
    if decision not in _DECISIONS:
        raise ValueError(f"decision must be one of {sorted(_DECISIONS)}.")
    for field, value in (
        ("reviewer", reviewer), ("reviewed_at", reviewed_at), ("rationale", rationale)
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string.")
    if not isinstance(queue, dict) or queue.get("workflow") != "gazette-route-reconstruction-review":
        raise ValueError("queue is not a supported route review queue.")

    updated = deepcopy(queue)
    instruction = next(
        (item for item in updated["instructions"] if item["instruction_id"] == instruction_id),
        None,
    )
    if instruction is None:
        raise ValueError(f"unknown instruction_id: {instruction_id}")
    candidate = next(
        (item for item in instruction["candidates"] if item["source_id"] == source_id),
        None,
    )
    if candidate is None:
        raise ValueError(f"source_id is not a candidate for {instruction_id}: {source_id}")

    if decision == "select":
        for other in instruction["candidates"]:
            if other["source_id"] != source_id and other["decision"] == "select":
                other["decision"] = "pending"
                other["review"] = None
        instruction["selected_source_id"] = source_id
        candidate["decision"] = "select"
        instruction["status"] = "selected"
    elif decision == "reject":
        candidate["decision"] = "reject"
        if instruction["selected_source_id"] == source_id:
            instruction["selected_source_id"] = None
        instruction["status"] = (
            "selected" if instruction["selected_source_id"] else
            "pending_review" if any(c["decision"] == "pending" for c in instruction["candidates"])
            else "unresolved"
        )
    else:
        candidate["decision"] = "needs_more_evidence"
        if instruction["selected_source_id"] == source_id:
            instruction["selected_source_id"] = None
        instruction["status"] = (
            "selected" if instruction["selected_source_id"] else "needs_more_evidence"
        )

    candidate["review"] = {
        "decision": decision,
        "reviewer": reviewer,
        "reviewed_at": reviewed_at,
        "rationale": rationale,
    }
    all_selected = all(item["status"] == "selected" for item in updated["instructions"])
    updated["status"] = "instructions_selected" if all_selected else "review_required"
    return updated


def route_review_readiness(queue: dict[str, Any]) -> dict[str, Any]:
    """Summarize road selection separately from unresolved non-road evidence."""
    if not isinstance(queue, dict) or queue.get("workflow") != "gazette-route-reconstruction-review":
        raise ValueError("queue is not a supported route review queue.")
    unresolved = [
        item["instruction_id"] for item in queue["instructions"]
        if item["status"] != "selected"
    ]
    selected = [
        item["instruction_id"] for item in queue["instructions"]
        if item["status"] == "selected"
    ]
    non_road = queue.get("non_road_instructions", [])
    unresolved_non_road = [
        item["instruction_id"] for item in non_road
        if item.get("status") != "resolved"
    ]
    return {
        "status": "road_instructions_selected" if not unresolved else "review_required",
        "selected_instruction_ids": selected,
        "unresolved_instruction_ids": unresolved,
        "unresolved_non_road_instruction_ids": unresolved_non_road,
        "ready_for_network_reconstruction": not unresolved,
        "ready_for_complete_route": not unresolved and not unresolved_non_road,
        "network_validation_status": "not_run",
        "route_approval_status": "not_approved",
    }


def build_direction_review_queues(parsed_route: dict[str, Any]) -> list[dict[str, Any]]:
    """Build independent analyst queues from a source-resolved Gazette route.

    Each direction remains separate. Road candidates are copied as source feature
    references; non-road instructions remain unresolved until a dedicated place/
    turn review contract is supplied. No candidate is selected automatically.
    """
    if not isinstance(parsed_route, dict):
        raise ValueError("parsed_route must be an object.")
    route = parsed_route.get("route")
    directions = parsed_route.get("directions")
    if not isinstance(route, dict) or not isinstance(directions, list) or not directions:
        raise ValueError("parsed_route needs route metadata and at least one direction.")
    route_id = route.get("route_id")
    if not isinstance(route_id, str) or not route_id.strip():
        raise ValueError("parsed_route.route.route_id must be a non-empty string.")

    queues = []
    seen_directions = set()
    for direction in directions:
        if not isinstance(direction, dict):
            raise ValueError("Each route direction must be an object.")
        label = direction.get("direction")
        if label not in {"outbound", "return"} or label in seen_directions:
            raise ValueError("Directions must be unique outbound/return entries.")
        seen_directions.add(label)
        source_instructions = direction.get("instructions")
        if not isinstance(source_instructions, list) or not source_instructions:
            raise ValueError(f"{label} direction must contain ordered instructions.")
        resolutions = []
        non_road_instructions = []
        for sequence, instruction in enumerate(source_instructions):
            if not isinstance(instruction, dict):
                raise ValueError(f"{label} instruction {sequence} must be an object.")
            instruction_id = f"{label}-{sequence:04d}"
            if instruction.get("instruction_type") != "road":
                non_road_instructions.append({
                    "instruction_id": instruction_id,
                    "sequence": sequence,
                    "source_text": instruction.get("source_text"),
                    "instruction_type": instruction.get("instruction_type", "unknown"),
                    "status": "unresolved",
                    "note": "Requires landmark, junction or terminal resolution; not consumed as a road edge.",
                })
                continue
            candidates = []
            matches = instruction.get("matches", [])
            if not isinstance(matches, list):
                raise ValueError(f"{label} instruction {sequence} matches must be a list.")
            for match in matches:
                if not isinstance(match, dict):
                    continue
                feature_id = match.get("feature_id")
                if not isinstance(feature_id, (str, int)) or isinstance(feature_id, bool):
                    continue
                candidates.append({
                    "source_id": str(feature_id),
                    "matched_aliases": [{
                        "field": match.get("match_attribute"),
                        "value": match.get("matched_name"),
                    }],
                })
            resolutions.append({
                "instruction_id": instruction_id,
                "instruction": instruction.get("source_text"),
                "status": instruction.get("resolution_status", "unresolved"),
                "candidates": candidates,
            })
        if not resolutions:
            raise ValueError("Direction contains no road instructions to review.")
        queue = build_route_review_queue(route_id, label, resolutions)
        queue["route_specification"] = {
            "source": deepcopy(parsed_route.get("source", {})),
            "route": deepcopy(route),
            "direction": deepcopy(direction),
        }
        queue["source_route_status"] = parsed_route.get("status")
        queue["non_road_instructions"] = non_road_instructions
        queues.append(queue)
    return queues
