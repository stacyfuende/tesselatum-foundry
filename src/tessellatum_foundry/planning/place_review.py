"""Source-backed, analyst-controlled Gazette place identity and anchor review.

Candidates remain non-authoritative until selected and separately approved.
Only approved source-backed coordinates are emitted as ordered route constraints;
anchor approval never certifies route validity or operation.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from tessellatum_foundry.planning.gazette_route import (
    GazetteRouteError,
    resolve_place_references,
)

_DECISIONS = {"select", "approve_anchor", "reject", "needs_more_evidence"}


def build_place_review_queue(
    parsed_route: dict[str, Any],
    gazetteer: dict[str, Any],
    *,
    gazetteer_artifact: dict[str, Any],
) -> dict[str, Any]:
    """Create an immutable-ready place review payload tied to one source Artifact."""
    if not isinstance(gazetteer_artifact, dict):
        raise ValueError("gazetteer_artifact must be an Artifact reference.")
    required = ("artifact_id", "version", "checksum")
    if any(not isinstance(gazetteer_artifact.get(key), str) or not gazetteer_artifact[key].strip()
           for key in required):
        raise ValueError("gazetteer_artifact needs artifact_id, version and checksum.")
    if gazetteer_artifact.get("artifact_role") != "place_gazetteer":
        raise ValueError("gazetteer Artifact must have role place_gazetteer.")
    if not isinstance(gazetteer_artifact.get("crs"), dict) or gazetteer_artifact["crs"] != {
        "authority": "EPSG", "code": 4326
    }:
        raise ValueError("place_gazetteer Artifact must be WGS84 (EPSG:4326).")
    try:
        resolved = resolve_place_references(parsed_route, gazetteer)
    except GazetteRouteError as error:
        raise ValueError(str(error)) from error

    entries: list[dict[str, Any]] = []

    def add_entry(entry_id: str, role: str, sequence: int | None, label: str, matches: list[dict[str, Any]]) -> None:
        candidates = []
        for match in matches:
            candidates.append({
                "source_id": match["source_id"],
                "name": match["name"],
                "coordinates": list(match["coordinates"]),
                "feature_type": match.get("feature_type", "place"),
                "source_record": {
                    "source": match.get("source"),
                    "source_version": match.get("source_version"),
                    "licence": match.get("licence"),
                    "source_uri": match.get("source_uri"),
                    "attribution": match.get("attribution"),
                },
                "gazetteer_artifact": {
                    "artifact_id": gazetteer_artifact["artifact_id"],
                    "version": gazetteer_artifact["version"],
                    "checksum": gazetteer_artifact["checksum"],
                },
                "decision": "pending",
                "review": None,
            })
        entries.append({
            "entry_id": entry_id,
            "role": role,
            "sequence": sequence,
            "gazette_text": label,
            "status": "pending_review" if candidates else "unresolved",
            "selected_source_id": None,
            "candidates": candidates,
        })

    route = resolved.get("route", {})
    terminal = route.get("place_resolution", {})
    for role in ("origin", "destination"):
        item = terminal.get(role, {})
        label = item.get("query")
        if isinstance(label, str) and label.strip():
            add_entry(f"terminal-{role}", role, None, label, item.get("matches", []))

    for direction in resolved.get("directions", []):
        label = direction.get("direction")
        for sequence, instruction in enumerate(direction.get("instructions", [])):
            if instruction.get("instruction_type") not in {"terminal", "junction", "landmark"}:
                continue
            add_entry(
                f"{label}-{sequence:04d}",
                instruction.get("instruction_type", "place"),
                sequence,
                instruction.get("source_text", ""),
                instruction.get("place_candidate_matches", instruction.get("place_matches", [])),
            )

    return {
        "workflow": "gazette-place-identity-review",
        "version": "1.0.0",
        "route_id": route.get("route_id"),
        "source": deepcopy(resolved.get("source", {})),
        "gazetteer_artifact": {
            "artifact_id": gazetteer_artifact["artifact_id"],
            "version": gazetteer_artifact["version"],
            "checksum": gazetteer_artifact["checksum"],
            "artifact_role": "place_gazetteer",
            "crs": {"authority": "EPSG", "code": 4326},
        },
        "entries": entries,
        "status": "review_required",
        "geometry_constraint_status": "requires_explicit_anchor_approval",
        "route_approval_status": "not_approved",
        "limitations": [
            "Gazetteer matches are source-backed identity candidates, not approved route anchors.",
            "Selecting a place records analyst identity review only; a separate approve_anchor decision is required before geometry can use its coordinates.",
            "Only exact normalized canonical names and explicitly supplied aliases are matched.",
            "Missing, incomplete or ambiguous Gazette instructions remain unresolved; no stages are inferred.",
        ],
    }


def record_place_candidate_decision(
    queue: dict[str, Any],
    *,
    entry_id: str,
    source_id: str,
    decision: str,
    reviewer: str,
    reviewed_at: str,
    rationale: str,
    max_snap_distance_m: float = 50.0,
) -> dict[str, Any]:
    """Return a copied queue with one explicit place-candidate decision."""
    if not isinstance(queue, dict) or queue.get("workflow") != "gazette-place-identity-review":
        raise ValueError("queue is not a Gazette place identity review queue.")
    if decision not in _DECISIONS:
        raise ValueError(f"decision must be one of {sorted(_DECISIONS)}.")
    if isinstance(max_snap_distance_m, bool) or not isinstance(max_snap_distance_m, (int, float)) or not 0 < max_snap_distance_m <= 1000:
        raise ValueError("max_snap_distance_m must be in (0, 1000].")
    for field, value in (("reviewer", reviewer), ("reviewed_at", reviewed_at), ("rationale", rationale)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string.")
    updated = deepcopy(queue)
    entry = next((item for item in updated["entries"] if item["entry_id"] == entry_id), None)
    if entry is None:
        raise ValueError(f"unknown entry_id: {entry_id}")
    candidate = next((item for item in entry["candidates"] if item["source_id"] == source_id), None)
    if candidate is None:
        raise ValueError(f"source_id is not a candidate for {entry_id}: {source_id}")

    if decision == "approve_anchor":
        if entry.get("selected_source_id") != source_id:
            raise ValueError("Select this place identity before approving it as a geometry anchor.")
        candidate["anchor_approved"] = True
        candidate["max_snap_distance_m"] = float(max_snap_distance_m)
        entry["status"] = "selected"
    elif decision == "select":
        for other in entry["candidates"]:
            other["anchor_approved"] = False
            other.pop("max_snap_distance_m", None)
            if other["source_id"] != source_id and other["decision"] == "select":
                other["decision"] = "pending"
                other["review"] = None
        entry["selected_source_id"] = source_id
        candidate["anchor_approved"] = False
        candidate.pop("max_snap_distance_m", None)
        entry["status"] = "selected"
    else:
        candidate["decision"] = decision
        candidate["anchor_approved"] = False
        candidate.pop("max_snap_distance_m", None)
        if entry["selected_source_id"] == source_id:
            entry["selected_source_id"] = None
        entry["status"] = (
            "selected" if entry["selected_source_id"] else
            "pending_review" if any(item["decision"] == "pending" for item in entry["candidates"])
            else "unresolved" if decision == "reject" else "needs_more_evidence"
        )
    candidate["decision"] = decision
    candidate["review"] = {
        "decision": decision,
        "reviewer": reviewer,
        "reviewed_at": reviewed_at,
        "rationale": rationale,
    }
    all_selected = all(item["status"] == "selected" for item in updated["entries"])
    all_anchors_approved = all(
        any(
            candidate.get("source_id") == item.get("selected_source_id")
            and candidate.get("anchor_approved") is True
            for candidate in item.get("candidates", [])
        )
        for item in updated["entries"]
    )
    geometry_ready = all_selected and all_anchors_approved
    has_intermediate_anchors = any(
        item.get("role") not in {"origin", "destination"}
        and any(
            candidate.get("source_id") == item.get("selected_source_id")
            and candidate.get("anchor_approved") is True
            for candidate in item.get("candidates", [])
        )
        for item in updated["entries"]
    )
    updated["status"] = (
        "place_anchors_approved" if geometry_ready
        else "place_identities_selected" if all_selected
        else "review_required"
    )
    updated["geometry_constraint_status"] = (
        "approved_terminal_and_intermediate" if geometry_ready and has_intermediate_anchors
        else "approved_terminal_only" if geometry_ready
        else "requires_explicit_anchor_approval"
    )
    return updated


def place_review_readiness(queue: dict[str, Any]) -> dict[str, Any]:
    """Report identity selection and anchor readiness without implying route approval."""
    if not isinstance(queue, dict) or queue.get("workflow") != "gazette-place-identity-review":
        raise ValueError("queue is not a Gazette place identity review queue.")
    selected = [item["entry_id"] for item in queue["entries"] if item["status"] == "selected"]
    unresolved = [item["entry_id"] for item in queue["entries"] if item["status"] != "selected"]
    approved = [item["entry_id"] for item in queue["entries"] if any(
        candidate.get("source_id") == item.get("selected_source_id") and candidate.get("anchor_approved") is True
        for candidate in item.get("candidates", [])
    )]
    unapproved = [item["entry_id"] for item in queue["entries"] if item["status"] == "selected" and item["entry_id"] not in approved]
    intermediate_approved = [
        item["entry_id"] for item in queue["entries"]
        if item.get("role") not in {"origin", "destination"}
        and item["entry_id"] in approved
    ]
    geometry_ready = not unresolved and not unapproved
    return {
        "status": "place_identities_selected" if not unresolved else "review_required",
        "selected_entry_ids": selected,
        "unresolved_entry_ids": unresolved,
        "ready_for_place_identity_review": not unresolved,
        "approved_anchor_entry_ids": approved,
        "unapproved_anchor_entry_ids": unapproved,
        "unsupported_intermediate_anchor_entry_ids": [],
        "approved_intermediate_anchor_entry_ids": intermediate_approved,
        "ready_for_geometry_constraints": geometry_ready,
        "geometry_constraint_status": (
            "approved_terminal_and_intermediate" if geometry_ready and intermediate_approved
            else "approved_terminal_only" if geometry_ready
            else "requires_explicit_anchor_approval"
        ),
        "route_approval_status": "not_approved",
    }
