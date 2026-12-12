"""Parse gazette route prose and resolve exact road-name matches in GeoJSON.

This first vertical slice is deliberately conservative: it does not invent
connectors, geocode landmarks, or claim that a matched road is bus-accessible.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any


class GazetteRouteError(ValueError):
    """Invalid gazette route or street-network input."""


_SPLIT = re.compile(r"\s*[–—]\s*|\s*,\s*|\s*;\s*")
_SPACE = re.compile(r"\s+")
_ROAD_SUFFIX = re.compile(
    r"\b(road|rd|street|st|avenue|ave|drive|dr|way|highway|hwy|"
    r"boulevard|lane|ln|bypass|expressway|motorway)\.?$",
    re.IGNORECASE,
)
_TERMINALS = {"terminal", "town", "bus station", "stage"}
_JUNCTIONS = {"junction", "roundabout", "round about", "interchange"}


def _normalise(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = value.casefold().replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    tokens = _SPACE.sub(" ", value).strip().split()
    abbreviations = {
        "rd": "road", "st": "street", "ave": "avenue", "av": "avenue",
        "dr": "drive", "hwy": "highway", "blvd": "boulevard", "ln": "lane",
    }
    return " ".join(abbreviations.get(token, token) for token in tokens)


def _instruction_type(text: str) -> str:
    normalized = _normalise(text)
    if _ROAD_SUFFIX.search(normalized):
        return "road"
    if any(term in normalized for term in _JUNCTIONS):
        return "junction"
    if any(term in normalized for term in _TERMINALS):
        return "terminal"
    return "landmark"


def parse_gazette_route(
    *,
    source: dict[str, Any],
    route: dict[str, Any],
    outbound_text: str,
    return_text: str | None = None,
) -> dict[str, Any]:
    """Create independent ordered outbound/return instruction sequences.

    Exact source text is retained unchanged. Delimiters are used only to propose
    instruction boundaries; every extracted item remains analyst-reviewable.
    """
    if not isinstance(source, dict) or not isinstance(route, dict):
        raise GazetteRouteError("source and route must be objects.")
    required_source = ("publication", "notice_number", "publication_date")
    if any(not isinstance(source.get(key), str) or not source[key].strip()
           for key in required_source):
        raise GazetteRouteError("source needs publication, notice_number and publication_date.")
    if not isinstance(route.get("route_id"), str) or not route["route_id"].strip():
        raise GazetteRouteError("route.route_id must be a non-empty string.")
    if not isinstance(route.get("origin"), str) or not route["origin"].strip():
        raise GazetteRouteError("route.origin must be a non-empty string.")
    if not isinstance(route.get("destination"), str) or not route["destination"].strip():
        raise GazetteRouteError("route.destination must be a non-empty string.")
    if not isinstance(outbound_text, str) or not outbound_text.strip():
        raise GazetteRouteError("outbound_text must be non-empty.")
    if return_text is not None and (not isinstance(return_text, str) or not return_text.strip()):
        raise GazetteRouteError("return_text must be non-empty when supplied.")

    def direction(label: str, text: str) -> dict[str, Any]:
        parts = [part.strip() for part in _SPLIT.split(text) if part.strip()]
        if not parts:
            raise GazetteRouteError(f"{label} contains no route instructions.")
        instructions = [
            {
                "sequence": index,
                "instruction_type": _instruction_type(part),
                "source_text": part,
                "normalized_text": _normalise(part),
                "required": True,
                "resolution_status": "unresolved",
                "matches": [],
            }
            for index, part in enumerate(parts)
        ]
        return {
            "direction": label,
            "source_text": text,
            "instructions": instructions,
            "status": "needs_resolution",
        }

    directions = [direction("outbound", outbound_text)]
    if return_text is not None:
        directions.append(direction("return", return_text))
    return {
        "source": {**source, "source_text_preserved": True},
        "route": {
            "route_id": route["route_id"].strip(),
            "origin": route["origin"].strip(),
            "destination": route["destination"].strip(),
        },
        "directions": directions,
        "status": "parsed_needs_review",
        "limitations": [
            "Instruction boundaries are deterministic delimiter-based suggestions and require source-text review.",
            "Road-name matches are exact normalized-name matches only; aliases are considered only when explicitly present in source attributes.",
            "Landmarks and junctions are not geocoded by this operation.",
            "A road-name match does not establish bus access, legal status, current operation, or directionality.",
            "No connecting geometry is fabricated when an instruction is unresolved.",
        ],
    }


def resolve_road_names(
    parsed_route: dict[str, Any],
    network: dict[str, Any],
) -> dict[str, Any]:
    """Attach exact name-match candidates to road instructions.

    Supported feature name attributes: name, name:en, official_name,
    alt_name, and ref. Values may be strings or lists of strings.
    """
    if not isinstance(parsed_route, dict) or not isinstance(parsed_route.get("directions"), list):
        raise GazetteRouteError("parsed_route must contain directions.")
    if not isinstance(network, dict) or network.get("type") != "FeatureCollection":
        raise GazetteRouteError("network must be a GeoJSON FeatureCollection.")
    features = network.get("features")
    if not isinstance(features, list):
        raise GazetteRouteError("network.features must be a list.")

    index: dict[str, list[dict[str, Any]]] = {}
    for position, feature in enumerate(features):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise GazetteRouteError(f"network.features[{position}] must be a Feature.")
        geometry = feature.get("geometry")
        properties = feature.get("properties") or {}
        if not isinstance(geometry, dict) or geometry.get("type") not in {
            "LineString", "MultiLineString"
        } or not isinstance(properties, dict):
            continue
        stable_id = feature.get("id", properties.get("osm_id", properties.get("id")))
        if stable_id is None or not str(stable_id).strip():
            stable_id = f"feature-{position}"
        names = []
        for key in ("name", "name:en", "official_name", "alt_name", "ref"):
            value = properties.get(key)
            if isinstance(value, str):
                names.extend(re.split(r"[;|]", value))
            elif isinstance(value, list):
                names.extend(item for item in value if isinstance(item, str))
        for name in names:
            normalized = _normalise(name)
            if normalized:
                index.setdefault(normalized, []).append({
                    "feature_id": str(stable_id),
                    "matched_name": name.strip(),
                    "match_attribute": next(
                        key for key in ("name", "name:en", "official_name", "alt_name", "ref")
                        if properties.get(key) == name
                        or isinstance(properties.get(key), list) and name in properties[key]
                        or isinstance(properties.get(key), str) and name in re.split(r"[;|]", properties[key])
                    ),
                })

    resolved = 0
    unresolved = 0
    ambiguous = 0
    for direction in parsed_route["directions"]:
        for instruction in direction.get("instructions", []):
            if instruction.get("instruction_type") != "road":
                instruction["resolution_status"] = "not_a_road_reference"
                continue
            candidates = index.get(instruction.get("normalized_text", ""), [])
            # Deduplicate aliases that resolve to the same feature.
            unique = {}
            for candidate in candidates:
                unique.setdefault(candidate["feature_id"], candidate)
            instruction["matches"] = list(unique.values())
            if len(unique) == 1:
                instruction["resolution_status"] = "matched"
                resolved += 1
            elif len(unique) > 1:
                instruction["resolution_status"] = "ambiguous"
                ambiguous += 1
            else:
                instruction["resolution_status"] = "unresolved"
                unresolved += 1
        road_states = [
            item["resolution_status"] for item in direction.get("instructions", [])
            if item.get("instruction_type") == "road"
        ]
        direction["status"] = (
            "matched_needs_review" if road_states and all(s == "matched" for s in road_states)
            else "contains_ambiguous_matches" if "ambiguous" in road_states
            else "contains_unresolved_roads"
        )
    result = {**parsed_route, "status": "matched_needs_review"}
    result["resolution_summary"] = {
        "matched_road_instructions": resolved,
        "ambiguous_road_instructions": ambiguous,
        "unresolved_road_instructions": unresolved,
        "geometry_constructed": False,
    }
    result["limitations"] = list(dict.fromkeys([
        *parsed_route.get("limitations", []),
        "This operation resolves names only; it does not order or connect street geometries.",
        "Features without stable source IDs receive positional fallback IDs and should be assigned durable IDs before publication.",
    ]))
    return result
