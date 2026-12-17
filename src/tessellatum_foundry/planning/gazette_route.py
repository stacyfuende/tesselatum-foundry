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
    # "St." is ambiguous: at the beginning of a place name it commonly means
    # "Saint", while at the end of a road name it means "Street". Resolve the
    # leading form before token-level road-abbreviation expansion.
    value = re.sub(r"^\s*st\.?\s+", "saint ", value, flags=re.IGNORECASE)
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
    *,
    preserve_existing: bool = False,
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
        # Supporting ways fetched only to interpret turn restrictions are not
        # Gazette route candidates. Legacy extracts without this flag stay eligible.
        if properties.get("route_way_requested") is False and properties.get("gazette_name_candidate") is not True:
            continue
        stable_id = feature.get("id", properties.get("osm_id", properties.get("id")))
        if stable_id is None or not str(stable_id).strip():
            stable_id = f"feature-{position}"
        names = []
        for key in ("name", "name:en", "official_name", "alt_name", "ref"):
            value = properties.get(key)
            if isinstance(value, str):
                names.extend((name, key) for name in re.split(r"[;|]", value))
            elif isinstance(value, list):
                names.extend((name, key) for name in value if isinstance(name, str))
        for name, key in names:
            normalized = _normalise(name)
            if normalized:
                index.setdefault(normalized, []).append({
                    "feature_id": str(stable_id),
                    "matched_name": name.strip(),
                    "match_attribute": key,
                })

    resolved = 0
    unresolved = 0
    ambiguous = 0
    for direction in parsed_route["directions"]:
        for instruction in direction.get("instructions", []):
            if instruction.get("instruction_type") != "road":
                instruction["resolution_status"] = "not_a_road_reference"
                continue
            existing = instruction.get("matches")
            if (
                preserve_existing
                and instruction.get("resolution_status") in {"matched", "ambiguous"}
                and isinstance(existing, list)
                and existing
                and all(
                    isinstance(match, dict)
                    and isinstance(match.get("feature_id"), (str, int))
                    and not isinstance(match.get("feature_id"), bool)
                    for match in existing
                )
            ):
                if instruction["resolution_status"] == "matched":
                    resolved += 1
                else:
                    ambiguous += 1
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
            "no_road_references" if not road_states
            else "matched_needs_review" if all(s == "matched" for s in road_states)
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


def resolve_place_references(
    parsed_route: dict[str, Any],
    gazetteer: dict[str, Any],
) -> dict[str, Any]:
    """Resolve named termini, junctions and landmarks against point GeoJSON.

    Only exact normalized names and explicitly supplied aliases are considered.
    A unique match is a candidate, not an approved anchor; callers must review
    the source record before copying its coordinates into reconstruction input.
    """
    if not isinstance(parsed_route, dict) or not isinstance(parsed_route.get("directions"), list):
        raise GazetteRouteError("parsed_route must contain directions.")
    if not isinstance(gazetteer, dict) or gazetteer.get("type") != "FeatureCollection":
        raise GazetteRouteError("gazetteer must be a GeoJSON FeatureCollection.")
    features = gazetteer.get("features")
    if not isinstance(features, list):
        raise GazetteRouteError("gazetteer.features must be a list.")

    index: dict[str, list[dict[str, Any]]] = {}
    for position, feature in enumerate(features):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise GazetteRouteError(f"gazetteer.features[{position}] must be a Feature.")
        geometry = feature.get("geometry")
        properties = feature.get("properties")
        if not isinstance(geometry, dict) or geometry.get("type") != "Point":
            continue
        coordinates = geometry.get("coordinates")
        if (not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in coordinates[:2])):
            raise GazetteRouteError(f"gazetteer.features[{position}] has invalid Point coordinates.")
        lon, lat = float(coordinates[0]), float(coordinates[1])
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise GazetteRouteError(f"gazetteer.features[{position}] coordinates are outside WGS84.")
        if not isinstance(properties, dict):
            raise GazetteRouteError(f"gazetteer.features[{position}] needs properties.")
        stable_id = feature.get("id", properties.get("source_id", properties.get("id")))
        if stable_id is None or not str(stable_id).strip():
            raise GazetteRouteError(f"gazetteer.features[{position}] needs a stable feature id.")
        canonical_name = properties.get("name")
        if not isinstance(canonical_name, str) or not canonical_name.strip():
            raise GazetteRouteError(f"gazetteer.features[{position}] needs properties.name.")
        aliases = properties.get("aliases", [])
        if not isinstance(aliases, list) or any(not isinstance(alias, str) for alias in aliases):
            raise GazetteRouteError(f"gazetteer.features[{position}] aliases must be a list of strings.")
        record = {
            "source_id": str(stable_id),
            "name": canonical_name.strip(),
            "coordinates": [lon, lat],
            "source": properties.get("source"),
            "source_version": properties.get("source_version"),
            "licence": properties.get("licence"),
            "source_uri": properties.get("source_uri"),
            "attribution": properties.get("attribution"),
            "feature_type": properties.get("feature_type", "place"),
        }
        for name in [canonical_name, *aliases]:
            normalized = _normalise(name)
            if normalized:
                index.setdefault(normalized, []).append(record)

    def candidates_for(label: str) -> list[dict[str, Any]]:
        unique: dict[str, dict[str, Any]] = {}
        for record in index.get(_normalise(label), []):
            unique.setdefault(record["source_id"], record)
        return list(unique.values())

    result = {**parsed_route, "route": dict(parsed_route.get("route", {}))}
    place_queries = {
        "origin": result["route"].get("origin"),
        "destination": result["route"].get("destination"),
    }
    terminal_matches = {}
    for role, label in place_queries.items():
        matches = candidates_for(label) if isinstance(label, str) and label.strip() else []
        terminal_matches[role] = {
            "query": label,
            "status": "unique_candidate_needs_review" if len(matches) == 1
                      else "ambiguous" if len(matches) > 1 else "unresolved",
            "matches": matches,
            "anchor_approved": False,
        }
    result["route"]["place_resolution"] = terminal_matches

    counts = {"unique_candidates": 0, "ambiguous": 0, "unresolved": 0}
    for direction in result["directions"]:
        for instruction in direction.get("instructions", []):
            if instruction.get("instruction_type") not in {"terminal", "junction", "landmark"}:
                continue
            matches = candidates_for(instruction.get("source_text", ""))
            status = ("unique_candidate_needs_review" if len(matches) == 1
                      else "ambiguous" if len(matches) > 1 else "unresolved")
            instruction["place_candidate_matches"] = matches
            instruction["place_matches"] = matches if len(matches) == 1 else []
            instruction["place_resolution_status"] = status
            counts[{"unique_candidate_needs_review": "unique_candidates",
                    "ambiguous": "ambiguous", "unresolved": "unresolved"}[status]] += 1
        direction["place_resolution_status"] = "needs_review"

    result["place_resolution_summary"] = counts
    result["status"] = "place_candidates_needs_review"
    result["limitations"] = list(dict.fromkeys([
        *result.get("limitations", []),
        "Point gazetteer matches are candidates only; coordinates are not promoted to route anchors until an analyst approves the source record.",
        "Only exact normalized canonical names and explicitly supplied aliases are matched; no fuzzy or external geocoding is performed.",
    ]))
    return result
