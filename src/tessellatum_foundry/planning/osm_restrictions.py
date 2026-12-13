"""Conservative normalization of OSM turn-restriction relations."""
from __future__ import annotations

import math
from typing import Any


def normalize_osm_turn_restrictions(
    relations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Normalize only supported single-via-node OSM restrictions.

    Unsupported, via-way, incomplete and malformed relations remain explicit
    review evidence. This does not interpret absence as unrestricted movement.
    """
    if not isinstance(relations, list) or len(relations) > 500:
        raise ValueError("OSM restriction collection must contain at most 500 relations.")
    supported = {
        "no_left_turn", "no_right_turn", "no_straight_on", "no_u_turn",
        "no_entry", "no_exit", "only_straight_on", "only_right_turn",
        "only_left_turn", "only_u_turn",
    }
    normalized: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for relation in relations:
        reason = None
        if not isinstance(relation, dict) or relation.get("type") != "relation":
            reason = "not_an_osm_relation"
        tags = relation.get("tags", {}) if isinstance(relation, dict) else {}
        members = relation.get("members", []) if isinstance(relation, dict) else []
        restriction = tags.get("restriction") if isinstance(tags, dict) else None
        if reason is None and not isinstance(tags, dict):
            reason = "missing_relation_tags"
        if reason is None and (tags.get("type") != "restriction" or restriction not in supported):
            reason = "unsupported_or_missing_restriction_tag"
        if reason is None and not isinstance(members, list):
            reason = "missing_relation_members"
        from_members = [
            item for item in members
            if isinstance(item, dict) and item.get("type") == "way" and item.get("role") == "from"
        ] if reason is None else []
        to_members = [
            item for item in members
            if isinstance(item, dict) and item.get("type") == "way" and item.get("role") == "to"
        ] if reason is None else []
        via_members = [
            item for item in members
            if isinstance(item, dict) and item.get("type") == "node" and item.get("role") == "via"
        ] if reason is None else []
        if reason is None and (
            len(from_members) != 1 or len(to_members) != 1 or len(via_members) != 1
        ):
            reason = "requires_one_from_way_one_to_way_and_one_via_node"
        if reason is None:
            member_refs = (from_members[0].get("ref"), to_members[0].get("ref"))
            if any(
                isinstance(value, bool) or not isinstance(value, int) or value <= 0
                for value in member_refs
            ):
                reason = "from_or_to_way_reference_is_invalid"
        via = via_members[0] if reason is None else {}
        lon, lat = via.get("lon"), via.get("lat")
        if reason is None and (
            isinstance(lon, bool) or isinstance(lat, bool)
            or not isinstance(lon, (int, float)) or not isinstance(lat, (int, float))
            or not math.isfinite(lon) or not math.isfinite(lat)
            or not -180 <= lon <= 180 or not -90 <= lat <= 90
        ):
            reason = "via_node_coordinates_unavailable"
        if reason is not None:
            unresolved.append({
                "relation_id": relation.get("id") if isinstance(relation, dict) else None,
                "reason": reason,
            })
            continue
        exceptions = tags.get("except", "")
        normalized.append({
            "id": relation.get("id"),
            "source_id": f"relation/{relation.get('id')}",
            "from_feature_id": f"way/{from_members[0].get('ref')}",
            "to_feature_id": f"way/{to_members[0].get('ref')}",
            "via_coordinates": [float(lon), float(lat)],
            "restriction": restriction,
            "except": [
                item.strip() for item in exceptions.replace(",", ";").split(";")
                if item.strip()
            ] if isinstance(exceptions, str) else [],
        })
    return normalized, unresolved
