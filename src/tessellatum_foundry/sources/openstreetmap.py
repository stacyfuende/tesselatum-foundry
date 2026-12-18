"""Bounded, provenance-preserving OpenStreetMap Overpass acquisition.

This adapter acquires current OSM road ways and restriction relations for a
small, explicit WGS84 bounding box. It does not infer legal access or approve
network topology. Raw response bytes are returned for durable archival.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

DEFAULT_OVERPASS_ENDPOINT = "https://overpass-api.de/api/interpreter"
DEFAULT_USER_AGENT = "TessellatumFoundry/0.1 (https://github.com/Tessellatum-Inc)"
DEFAULT_TIMEOUT_SECONDS = 60.0
MAX_BBOX_AREA_DEGREES = 0.25
MAX_BBOX_SPAN_DEGREES = 0.5
MAX_RESPONSE_BYTES = 50 * 1024 * 1024


class OpenStreetMapAcquisitionError(RuntimeError):
    """Raised when an Overpass request or response cannot be trusted."""


@dataclass(frozen=True)
class BoundingBox:
    """WGS84 bounding box in west, south, east, north order."""

    west: float
    south: float
    east: float
    north: float

    def validate(self) -> None:
        values = (self.west, self.south, self.east, self.north)
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in values):
            raise ValueError("Bounding-box coordinates must be numeric.")
        if not (-180 <= self.west < self.east <= 180):
            raise ValueError("Bounding-box longitude bounds are invalid.")
        if not (-90 <= self.south < self.north <= 90):
            raise ValueError("Bounding-box latitude bounds are invalid.")
        if self.east - self.west > MAX_BBOX_SPAN_DEGREES:
            raise ValueError("Bounding box is too wide for a targeted Overpass request.")
        if self.north - self.south > MAX_BBOX_SPAN_DEGREES:
            raise ValueError("Bounding box is too tall for a targeted Overpass request.")
        if (self.east - self.west) * (self.north - self.south) > MAX_BBOX_AREA_DEGREES:
            raise ValueError("Bounding box exceeds the targeted Overpass area limit.")

    def overpass_tuple(self) -> str:
        return f"{self.south},{self.west},{self.north},{self.east}"

    def as_dict(self) -> dict[str, float]:
        return {
            "west": float(self.west),
            "south": float(self.south),
            "east": float(self.east),
            "north": float(self.north),
        }


@dataclass(frozen=True)
class OSMExtract:
    """An acquisition result plus the exact raw bytes needed for archival."""

    acquisition: dict[str, Any]
    feature_collection: dict[str, Any]
    restriction_relations: list[dict[str, Any]]
    raw_response: bytes

    def as_dict(self) -> dict[str, Any]:
        """Return JSON-compatible derived data; raw bytes remain separately accessible."""
        return {
            "acquisition": self.acquisition,
            "feature_collection": self.feature_collection,
            "restriction_relations": self.restriction_relations,
        }


Transport = Callable[[str, bytes, float, str], bytes]


def _http_transport(endpoint: str, payload: bytes, timeout: float, user_agent: str) -> bytes:
    request = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": user_agent,
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    return body


def build_overpass_query(bbox: BoundingBox) -> str:
    """Build a read-only query for road ways and restriction relations."""
    bbox.validate()
    area = bbox.overpass_tuple()
    return (
        "[out:json][timeout:45];\n"
        "(\n"
        f'  way["highway"]({area});\n'
        f'  relation["type"="restriction"]({area});\n'
        ");\n"
        "out geom meta;"
    )


def _as_feature(element: dict[str, Any]) -> dict[str, Any] | None:
    if element.get("type") != "way":
        return None
    osm_id = element.get("id")
    if isinstance(osm_id, bool) or not isinstance(osm_id, int) or osm_id <= 0:
        return None
    geometry = element.get("geometry")
    if not isinstance(geometry, list) or len(geometry) < 2:
        return None
    coordinates: list[list[float]] = []
    for point in geometry:
        if not isinstance(point, dict):
            return None
        lon, lat = point.get("lon"), point.get("lat")
        if (
            isinstance(lon, bool) or isinstance(lat, bool)
            or not isinstance(lon, (int, float)) or not isinstance(lat, (int, float))
            or not -180 <= lon <= 180 or not -90 <= lat <= 90
        ):
            return None
        coordinates.append([float(lon), float(lat)])
    tags = element.get("tags")
    if not isinstance(tags, dict):
        tags = {}
    properties = dict(tags)
    properties.update({
        "osm_type": "way",
        "osm_id": osm_id,
        "osm_version": element.get("version"),
        "osm_timestamp": element.get("timestamp"),
        "osm_changeset": element.get("changeset"),
        "osm_user": element.get("user"),
        "osm_uid": element.get("uid"),
    })
    return {
        "type": "Feature",
        "id": f"way/{osm_id}",
        "geometry": {"type": "LineString", "coordinates": coordinates},
        "properties": properties,
    }


def acquire_current_roads(
    bbox: BoundingBox,
    *,
    endpoint: str = DEFAULT_OVERPASS_ENDPOINT,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    user_agent: str = DEFAULT_USER_AGENT,
    retrieved_at: datetime | None = None,
    transport: Transport | None = None,
) -> OSMExtract:
    """Acquire current road ways and restriction relations for a bounded AOI.

    The transport is injectable so tests and controlled deployments never need
    to call a public Overpass instance. The caller is responsible for storing
    raw_response and derived artifacts in durable, versioned storage.
    """
    bbox.validate()
    if not endpoint.startswith("https://"):
        raise ValueError("Overpass endpoint must use HTTPS.")
    if not user_agent.strip() or "TessellatumFoundry" not in user_agent:
        raise ValueError("A descriptive TessellatumFoundry User-Agent is required.")
    if isinstance(timeout, bool) or timeout <= 0:
        raise ValueError("timeout must be a positive number.")

    query = build_overpass_query(bbox)
    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    requester = transport or _http_transport
    try:
        raw = requester(endpoint, payload, float(timeout), user_agent)
    except Exception as error:
        raise OpenStreetMapAcquisitionError("Overpass acquisition request failed.") from error
    if not isinstance(raw, bytes):
        raise OpenStreetMapAcquisitionError("Overpass transport must return raw response bytes.")
    if len(raw) > MAX_RESPONSE_BYTES:
        raise OpenStreetMapAcquisitionError("Overpass response exceeds the configured size limit.")

    try:
        document = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise OpenStreetMapAcquisitionError("Overpass returned invalid JSON.") from error
    if not isinstance(document, dict) or not isinstance(document.get("elements"), list):
        raise OpenStreetMapAcquisitionError("Overpass response has no elements array.")
    if document.get("remark"):
        raise OpenStreetMapAcquisitionError("Overpass reported an incomplete or failed query.")

    elements = document["elements"]
    features = [
        feature for element in elements
        if isinstance(element, dict)
        if (feature := _as_feature(element)) is not None
    ]
    relations = [
        element for element in elements
        if isinstance(element, dict) and element.get("type") == "relation"
        and isinstance(element.get("tags"), dict)
        and element["tags"].get("type") == "restriction"
    ]
    retrieved = retrieved_at or datetime.now(UTC)
    if retrieved.tzinfo is None:
        raise ValueError("retrieved_at must be timezone-aware.")
    retrieved_iso = retrieved.astimezone(UTC).isoformat()
    osm3s = document.get("osm3s") if isinstance(document.get("osm3s"), dict) else {}
    timestamps = [
        element["timestamp"] for element in elements
        if isinstance(element, dict) and isinstance(element.get("timestamp"), str)
    ]
    source_timestamp = osm3s.get("timestamp_osm_base") or (max(timestamps) if timestamps else None)
    raw_hash = hashlib.sha256(raw).hexdigest()
    query_hash = hashlib.sha256(query.encode("utf-8")).hexdigest()

    acquisition = {
        "acquisition_id": f"osm-overpass-{retrieved.strftime('%Y%m%dT%H%M%SZ')}-{raw_hash[:12]}",
        "source": "OpenStreetMap",
        "provider": "Overpass API",
        "endpoint": endpoint,
        "retrieved_at": retrieved_iso,
        "source_timestamp": source_timestamp,
        "query": query,
        "query_sha256": query_hash,
        "area_of_interest_wgs84": bbox.as_dict(),
        "raw_response_sha256": raw_hash,
        "raw_response_bytes": len(raw),
        "element_count": len(elements),
        "road_feature_count": len(features),
        "restriction_relation_count": len(relations),
        "licence": "Open Database License (ODbL) 1.0",
        "attribution": "© OpenStreetMap contributors",
        "attribution_url": "https://www.openstreetmap.org/copyright",
        "collector": "Tessellatum Foundry bounded Overpass adapter",
        "coverage_notes": [
            "Only highway ways and type=restriction relations returned by the query are included.",
            "A missing OSM tag is unknown, not evidence that a restriction or access rule does not exist.",
            "Overpass results describe the OSM database at acquisition time, not verified real-world conditions.",
            "The bounding-box query can omit relations whose relevant members lie outside the requested area.",
        ],
    }
    feature_collection = {
        "type": "FeatureCollection",
        "name": "osm_current_roads",
        "features": features,
        "source": {
            "acquisition_id": acquisition["acquisition_id"],
            "source": "OpenStreetMap",
            "retrieved_at": retrieved_iso,
            "source_timestamp": source_timestamp,
            "coordinate_reference_system": "EPSG:4326",
        },
    }
    return OSMExtract(
        acquisition=acquisition,
        feature_collection=feature_collection,
        restriction_relations=relations,
        raw_response=raw,
    )


def build_overpass_way_ids_query(osm_way_ids: list[int]) -> str:
    """Build a targeted query for exact OSM ways and restrictions referencing them."""
    ids = _validate_osm_way_ids(osm_way_ids)
    joined = ",".join(str(value) for value in ids)
    return (
        "[out:json][timeout:45];\n"
        f"way(id:{joined})->.routeways;\n"
        ".routeways out meta geom;\n"
        "rel(bw.routeways)->.restrictions;\n"
        ".restrictions out meta geom;\n"
        "way(r.restrictions)->.restrictionways;\n"
        ".restrictionways out meta geom;"
    )


def _validate_osm_way_ids(osm_way_ids: list[int]) -> list[int]:
    if not isinstance(osm_way_ids, list) or not 1 <= len(osm_way_ids) <= 500:
        raise ValueError("osm_way_ids must contain between 1 and 500 OSM way IDs.")
    values: list[int] = []
    for value in osm_way_ids:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError("Every OSM way ID must be a positive integer.")
        if value not in values:
            values.append(value)
    if len(values) > 500:
        raise ValueError("At most 500 unique OSM way IDs may be acquired at once.")
    return values


def acquire_current_ways(
    osm_way_ids: list[int],
    *,
    endpoint: str = DEFAULT_OVERPASS_ENDPOINT,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    user_agent: str = DEFAULT_USER_AGENT,
    retrieved_at: datetime | None = None,
    transport: Transport | None = None,
) -> OSMExtract:
    """Acquire only specified OSM ways plus restriction relations referencing them.

    This is the preferred route-scoped acquisition path when a routing provider
    returns OSM way IDs. It does not request a city-wide or corridor-wide extract.
    """
    ids = _validate_osm_way_ids(osm_way_ids)
    if not endpoint.startswith("https://"):
        raise ValueError("Overpass endpoint must use HTTPS.")
    if not user_agent.strip() or "TessellatumFoundry" not in user_agent:
        raise ValueError("A descriptive TessellatumFoundry User-Agent is required.")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError("timeout must be a positive number.")

    query = build_overpass_way_ids_query(ids)
    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    requester = transport or _http_transport
    try:
        raw = requester(endpoint, payload, float(timeout), user_agent)
    except Exception as error:
        raise OpenStreetMapAcquisitionError("Overpass acquisition request failed.") from error
    if not isinstance(raw, bytes):
        raise OpenStreetMapAcquisitionError("Overpass transport must return raw response bytes.")
    if len(raw) > MAX_RESPONSE_BYTES:
        raise OpenStreetMapAcquisitionError("Overpass response exceeds the configured size limit.")
    try:
        document = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise OpenStreetMapAcquisitionError("Overpass returned invalid JSON.") from error
    if not isinstance(document, dict) or not isinstance(document.get("elements"), list):
        raise OpenStreetMapAcquisitionError("Overpass response has no elements array.")
    if document.get("remark"):
        raise OpenStreetMapAcquisitionError("Overpass reported an incomplete or failed query.")

    elements = document["elements"]
    features = [
        feature for element in elements
        if isinstance(element, dict)
        if (feature := _as_feature(element)) is not None
    ]
    requested_ids = set(ids)
    relations = [
        element for element in elements
        if isinstance(element, dict)
        and element.get("type") == "relation"
        and isinstance(element.get("tags"), dict)
        and element["tags"].get("type") == "restriction"
    ]
    acquired_ids = {
        feature["properties"]["osm_id"] for feature in features
    }
    restriction_member_way_ids = sorted({
        member["ref"]
        for relation in relations
        for member in relation.get("members", [])
        if isinstance(member, dict)
        and member.get("type") == "way"
        and isinstance(member.get("ref"), int)
        and not isinstance(member.get("ref"), bool)
        and member["ref"] > 0
    })
    restriction_support_ids = set(restriction_member_way_ids) - requested_ids
    for feature in features:
        properties = feature["properties"]
        osm_id = properties["osm_id"]
        properties["route_way_requested"] = osm_id in requested_ids
        properties["restriction_member_support"] = osm_id in restriction_support_ids
    retrieved = retrieved_at or datetime.now(UTC)
    if retrieved.tzinfo is None:
        raise ValueError("retrieved_at must be timezone-aware.")
    retrieved_iso = retrieved.astimezone(UTC).isoformat()
    osm3s = document.get("osm3s") if isinstance(document.get("osm3s"), dict) else {}
    raw_hash = hashlib.sha256(raw).hexdigest()
    query_hash = hashlib.sha256(query.encode("utf-8")).hexdigest()
    missing_ids = [value for value in ids if value not in acquired_ids]
    acquisition = {
        "acquisition_id": f"osm-overpass-ways-{retrieved.strftime('%Y%m%dT%H%M%SZ')}-{raw_hash[:12]}",
        "source": "OpenStreetMap",
        "provider": "Overpass API",
        "endpoint": endpoint,
        "retrieved_at": retrieved_iso,
        "source_timestamp": osm3s.get("timestamp_osm_base"),
        "query": query,
        "query_sha256": query_hash,
        "area_of_interest_wgs84": None,
        "requested_osm_way_ids": ids,
        "acquired_osm_way_ids": sorted(acquired_ids),
        "missing_osm_way_ids": missing_ids,
        "raw_response_sha256": raw_hash,
        "raw_response_bytes": len(raw),
        "element_count": len(elements),
        "road_feature_count": len(features),
        "restriction_relation_count": len(relations),
        "restriction_member_way_ids": restriction_member_way_ids,
        "acquired_restriction_member_way_ids": sorted(
            set(restriction_member_way_ids) & acquired_ids
        ),
        "missing_restriction_member_way_ids": sorted(
            set(restriction_member_way_ids) - acquired_ids
        ),
        "licence": "Open Database License (ODbL) 1.0",
        "attribution": "© OpenStreetMap contributors",
        "attribution_url": "https://www.openstreetmap.org/copyright",
        "collector": "Tessellatum Foundry route-scoped Overpass way-ID adapter",
        "coverage_notes": [
            "Explicit route way IDs, restriction relations referencing them, and all way members of those returned relations were queried.",
            "Restriction-member ways are acquired as supporting evidence and are not automatically treated as route geometry.",
            "Missing requested way IDs are reported and are not silently substituted.",
            "A missing restriction relation is not proof that no restriction exists; OSM relation completeness is not guaranteed.",
            "OSM describes the database at acquisition time, not verified real-world or legal bus access.",
        ],
    }
    feature_collection = {
        "type": "FeatureCollection",
        "name": "osm_route_scoped_roads",
        "features": features,
        "source": {
            "acquisition_id": acquisition["acquisition_id"],
            "source": "OpenStreetMap",
            "retrieved_at": retrieved_iso,
            "source_timestamp": acquisition["source_timestamp"],
            "coordinate_reference_system": "EPSG:4326",
        },
    }
    return OSMExtract(
        acquisition=acquisition,
        feature_collection=feature_collection,
        restriction_relations=relations,
        raw_response=raw,
    )



def _road_name_variants(value: str) -> set[str]:
    """Return conservative exact-name variants for common Gazette road suffixes."""
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    normalized = normalized.casefold().replace("&", " and ")
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    normalized = " ".join(normalized.split())
    variants = {value.strip(), normalized}
    suffixes = {
        " rd": " road", " st": " street", " ave": " avenue",
        " av": " avenue", " dr": " drive", " hwy": " highway",
        " blvd": " boulevard", " ln": " lane",
    }
    for short, expanded in suffixes.items():
        if normalized.endswith(short):
            variants.add(normalized[:-len(short)] + expanded)
    return {item for item in variants if item}


def _normalise_road_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    normalized = normalized.casefold().replace("&", " and ")
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    tokens = " ".join(normalized.split()).split()
    abbreviations = {
        "rd": "road", "st": "street", "ave": "avenue", "av": "avenue",
        "dr": "drive", "hwy": "highway", "blvd": "boulevard", "ln": "lane",
    }
    return " ".join(abbreviations.get(token, token) for token in tokens)


def build_named_road_query(road_names: list[str], bbox: BoundingBox) -> str:
    """Build a bounded exact-name query for Gazette-referenced OSM highway ways."""
    bbox.validate()
    if not isinstance(road_names, list) or not 1 <= len(road_names) <= 30:
        raise ValueError("road_names must contain between 1 and 30 names.")
    names = []
    seen = set()
    for value in road_names:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 160:
            raise ValueError("Every road name must be a non-empty string of at most 160 characters.")
        if any(ord(character) < 32 for character in value):
            raise ValueError("Road names cannot contain control characters.")
        # Prefer the canonical lowercase spelling when variants differ only
        # by case. The Overpass regex is case-insensitive, so retaining both
        # spellings adds no coverage and makes output depend on set iteration.
        for variant in sorted(_road_name_variants(value), key=lambda item: (item != item.casefold(), item)):
            key = variant.casefold()
            if key not in seen:
                names.append(variant)
                seen.add(key)
    escaped = [re.escape(name).replace('"', r'\"') for name in names]
    expression = "^(?:" + "|".join(escaped) + ")$"
    if len(expression) > 12000:
        raise ValueError("Expanded Gazette road-name query exceeds the safe expression limit.")
    keys = "^(?:name|name:en|official_name|alt_name|ref)$"
    area = bbox.overpass_tuple()
    return (
        "[out:json][timeout:30];\n"
        f'way["highway"][~"{keys}"~"{expression}",i]({area})->.gazetteroads;\n'
        ".gazetteroads out meta geom;\n"
        "rel(bw.gazetteroads)->.gazetterestrictions;\n"
        ".gazetterestrictions out meta geom;\n"
        "way(r.gazetterestrictions)->.gazetterestrictionways;\n"
        ".gazetterestrictionways out meta geom;"
    )


def acquire_named_road_candidates(
    road_names: list[str],
    bbox: BoundingBox,
    *,
    endpoint: str = DEFAULT_OVERPASS_ENDPOINT,
    timeout: float = 30.0,
    user_agent: str = DEFAULT_USER_AGENT,
    retrieved_at: datetime | None = None,
    transport: Transport | None = None,
) -> OSMExtract:
    """Acquire only exact Gazette-named highway ways inside a bounded AOI."""
    query = build_named_road_query(road_names, bbox)
    if not isinstance(endpoint, str) or not endpoint.startswith("https://"):
        raise ValueError("Overpass endpoint must use HTTPS.")
    if not isinstance(user_agent, str) or "TessellatumFoundry" not in user_agent:
        raise ValueError("A descriptive TessellatumFoundry User-Agent is required.")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= timeout <= 60:
        raise ValueError("Overpass timeout must be between 1 and 60 seconds.")
    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    requester = transport or _http_transport
    try:
        raw = requester(endpoint, payload, float(timeout), user_agent)
    except Exception as error:
        raise OpenStreetMapAcquisitionError("Overpass named-road acquisition request failed.") from error
    if not isinstance(raw, bytes) or len(raw) > MAX_RESPONSE_BYTES:
        raise OpenStreetMapAcquisitionError("Overpass named-road response is invalid or exceeds the size limit.")
    try:
        document = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise OpenStreetMapAcquisitionError("Overpass returned invalid named-road JSON.") from error
    if not isinstance(document, dict) or not isinstance(document.get("elements"), list) or document.get("remark"):
        raise OpenStreetMapAcquisitionError("Overpass named-road response is incomplete or invalid.")
    requested = {_normalise_road_name(name) for name in road_names}
    features_by_id = {}
    candidate_ids = set()
    relations = [
        element for element in document["elements"]
        if isinstance(element, dict)
        and element.get("type") == "relation"
        and isinstance(element.get("tags"), dict)
        and element["tags"].get("type") == "restriction"
    ]
    restriction_member_ids = {
        member["ref"]
        for relation in relations
        for member in relation.get("members", [])
        if isinstance(member, dict)
        and member.get("type") == "way"
        and isinstance(member.get("ref"), int)
        and not isinstance(member.get("ref"), bool)
        and member["ref"] > 0
    }
    for element in document["elements"]:
        if not isinstance(element, dict):
            continue
        feature = _as_feature(element)
        if feature is None:
            continue
        props = feature["properties"]
        aliases = []
        for key in ("name", "name:en", "official_name", "alt_name", "ref"):
            value = props.get(key)
            if isinstance(value, str):
                aliases.extend(part.strip() for part in re.split(r"[;|]", value) if part.strip())
            elif isinstance(value, list):
                aliases.extend(part.strip() for part in value if isinstance(part, str) and part.strip())
        osm_id = props["osm_id"]
        if any(_normalise_road_name(name) in requested for name in aliases):
            candidate_ids.add(osm_id)
        features_by_id.setdefault(osm_id, feature)
    features = list(features_by_id.values())
    for feature in features:
        osm_id = feature["properties"]["osm_id"]
        feature["properties"]["route_way_requested"] = False
        feature["properties"]["gazette_name_candidate"] = osm_id in candidate_ids
        feature["properties"]["gazette_name_candidate_status"] = (
            "unreviewed" if osm_id in candidate_ids else "not_a_name_match"
        )
        feature["properties"]["restriction_member_support"] = (
            osm_id in restriction_member_ids and osm_id not in candidate_ids
        )
    retrieved = retrieved_at or datetime.now(UTC)
    if retrieved.tzinfo is None:
        raise ValueError("retrieved_at must be timezone-aware.")
    retrieved_iso = retrieved.astimezone(UTC).isoformat()
    osm3s = document.get("osm3s") if isinstance(document.get("osm3s"), dict) else {}
    raw_hash = hashlib.sha256(raw).hexdigest()
    acquisition = {
        "acquisition_id": f"osm-overpass-named-roads-{retrieved.strftime('%Y%m%dT%H%M%SZ')}-{raw_hash[:12]}",
        "source": "OpenStreetMap", "provider": "Overpass API", "endpoint": endpoint,
        "retrieved_at": retrieved_iso, "source_timestamp": osm3s.get("timestamp_osm_base"),
        "query": query, "query_sha256": hashlib.sha256(query.encode("utf-8")).hexdigest(),
        "area_of_interest_wgs84": bbox.as_dict(), "requested_road_names": list(road_names),
        "candidate_osm_way_ids": sorted(candidate_ids),
        "restriction_relation_count": len(relations),
        "restriction_member_way_ids": sorted(restriction_member_ids),
        "acquired_restriction_member_way_ids": sorted(restriction_member_ids & set(features_by_id)),
        "missing_restriction_member_way_ids": sorted(restriction_member_ids - set(features_by_id)),
        "road_feature_count": len(features),
        "raw_response_sha256": raw_hash, "raw_response_bytes": len(raw),
        "licence": "Open Database License (ODbL) 1.0",
        "attribution": "© OpenStreetMap contributors",
        "attribution_url": "https://www.openstreetmap.org/copyright",
        "coverage_notes": [
            "Only exact Gazette-named highway ways inside the bounded AOI and their returned turn-restriction members are included.",
            "Name matches are candidates, not approved roads; support ways are not route candidates.",
            "Missing names or restriction members may reflect OSM coverage or relation completeness.",
            "OSM geometry and tags do not establish legal bus access or current operational status.",
        ],
    }
    collection = {
        "type": "FeatureCollection", "name": "osm_gazette_named_road_candidates",
        "features": features,
        "source": {"acquisition_id": acquisition["acquisition_id"], "source": "OpenStreetMap",
                   "retrieved_at": retrieved_iso, "coordinate_reference_system": "EPSG:4326"},
    }
    return OSMExtract(acquisition, collection, relations, raw)


def build_named_place_query(place_names: list[str], bbox: BoundingBox) -> str:
    """Build a selective Overpass query for exact Gazette place references."""
    bbox.validate()
    if not isinstance(place_names, list) or not 1 <= len(place_names) <= 100:
        raise ValueError("place_names must contain between 1 and 100 names.")
    names = []
    for value in place_names:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 160:
            raise ValueError("Every place name must be a non-empty string of at most 160 characters.")
        name = value.strip()
        if any(ord(character) < 32 for character in name):
            raise ValueError("Place names cannot contain control characters.")
        if name.casefold() not in {item.casefold() for item in names}:
            names.append(name)
    if len(names) > 100:
        raise ValueError("At most 100 unique place names may be queried.")
    escaped = [
        re.escape(name).replace('"', r'\"')
        for name in names
    ]
    expression = "(?:^|;)\\s*(?:" + "|".join(escaped) + ")\\s*(?:;|$)"
    key_expression = "^(?:name|name:en|official_name|alt_name)$"
    area = bbox.overpass_tuple()
    return (
        "[out:json][timeout:30];\n"
        "(\n"
        f'  node[~"{key_expression}"~"{expression}",i]({area});\n'
        f'  way[~"{key_expression}"~"{expression}",i]({area});\n'
        f'  relation[~"{key_expression}"~"{expression}",i]({area});\n'
        ");\n"
        "out center meta tags;"
    )


def _normalise_osm_place_name(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", decomposed.casefold()).split())


def acquire_named_place_candidates(
    place_names: list[str],
    bbox: BoundingBox,
    *,
    endpoint: str = DEFAULT_OVERPASS_ENDPOINT,
    timeout: float = 30.0,
    user_agent: str = DEFAULT_USER_AGENT,
    retrieved_at: datetime | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    """Acquire only named OSM place candidates referenced by a parsed Gazette route.

    Nodes use their exact coordinates; ways/relations use Overpass's supplied
    center point. Results are candidates only and require analyst review.
    """
    query = build_named_place_query(place_names, bbox)
    if not endpoint.startswith("https://"):
        raise ValueError("Overpass endpoint must use HTTPS.")
    if not user_agent.strip() or "TessellatumFoundry" not in user_agent:
        raise ValueError("A descriptive TessellatumFoundry User-Agent is required.")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= timeout <= 60:
        raise ValueError("timeout must be between 1 and 60 seconds.")

    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    requester = transport or _http_transport
    try:
        raw = requester(endpoint, payload, float(timeout), user_agent)
    except Exception as error:
        raise OpenStreetMapAcquisitionError("Overpass place acquisition request failed.") from error
    if not isinstance(raw, bytes) or len(raw) > MAX_RESPONSE_BYTES:
        raise OpenStreetMapAcquisitionError("Overpass place response is invalid or exceeds the size limit.")
    try:
        document = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise OpenStreetMapAcquisitionError("Overpass returned invalid place JSON.") from error
    if not isinstance(document, dict) or not isinstance(document.get("elements"), list):
        raise OpenStreetMapAcquisitionError("Overpass place response has no elements array.")
    if document.get("remark"):
        raise OpenStreetMapAcquisitionError("Overpass reported an incomplete place query.")

    requested = {_normalise_osm_place_name(name) for name in place_names}
    features = []
    seen = set()
    for element in document["elements"]:
        if not isinstance(element, dict):
            continue
        osm_type, osm_id = element.get("type"), element.get("id")
        if (
            osm_type not in {"node", "way", "relation"}
            or isinstance(osm_id, bool) or not isinstance(osm_id, int) or osm_id <= 0
            or (osm_type, osm_id) in seen
        ):
            continue
        tags = element.get("tags")
        if not isinstance(tags, dict):
            continue
        names = []
        for key in ("name", "name:en", "official_name", "alt_name"):
            value = tags.get(key)
            if isinstance(value, str):
                names.extend(part.strip() for part in re.split(r"[;|]", value) if part.strip())
        if not any(_normalise_osm_place_name(name) in requested for name in names):
            continue
        canonical = next(
            (tags[key].strip() for key in ("name", "name:en", "official_name", "alt_name")
             if isinstance(tags.get(key), str) and tags[key].strip()),
            None,
        )
        if canonical is None:
            continue
        if osm_type == "node":
            lon, lat = element.get("lon"), element.get("lat")
        else:
            center = element.get("center")
            lon = center.get("lon") if isinstance(center, dict) else None
            lat = center.get("lat") if isinstance(center, dict) else None
        if (
            isinstance(lon, bool) or isinstance(lat, bool)
            or not isinstance(lon, (int, float)) or not isinstance(lat, (int, float))
            or not -180 <= lon <= 180 or not -90 <= lat <= 90
        ):
            continue
        aliases = []
        for key in ("name:en", "official_name", "alt_name"):
            value = tags.get(key)
            if isinstance(value, str):
                aliases.extend(part.strip() for part in re.split(r"[;|]", value) if part.strip())
        properties = {
            "name": canonical,
            "aliases": sorted(set(aliases) - {canonical}),
            "source": "OpenStreetMap",
            "source_version": element.get("timestamp"),
            "licence": "ODbL-1.0",
            "source_uri": "https://www.openstreetmap.org/copyright",
            "attribution": "© OpenStreetMap contributors",
            "feature_type": next(
                (tags[key] for key in ("place", "amenity", "shop", "tourism", "public_transport", "railway", "highway")
                 if isinstance(tags.get(key), str)),
                "place",
            ),
            "osm_type": osm_type,
            "osm_id": osm_id,
            "osm_version": element.get("version"),
            "osm_timestamp": element.get("timestamp"),
            "tags": {
                key: value for key, value in tags.items()
                if key in {
                    "name", "name:en", "official_name", "alt_name", "place",
                    "amenity", "shop", "tourism", "public_transport", "railway",
                    "highway", "ref", "operator", "network", "boundary", "wikidata",
                } and isinstance(value, (str, int, float, bool))
            },
        }
        features.append({
            "type": "Feature",
            "id": f"{osm_type}/{osm_id}",
            "geometry": {"type": "Point", "coordinates": [float(lon), float(lat)]},
            "properties": properties,
        })
        seen.add((osm_type, osm_id))
        if len(features) > 500:
            raise OpenStreetMapAcquisitionError("Overpass returned more than 500 named place candidates.")

    retrieved = retrieved_at or datetime.now(UTC)
    if retrieved.tzinfo is None:
        raise ValueError("retrieved_at must be timezone-aware.")
    retrieved_iso = retrieved.astimezone(UTC).isoformat()
    osm3s = document.get("osm3s") if isinstance(document.get("osm3s"), dict) else {}
    raw_hash = hashlib.sha256(raw).hexdigest()
    query_hash = hashlib.sha256(query.encode("utf-8")).hexdigest()
    acquisition = {
        "acquisition_id": f"osm-overpass-places-{retrieved.strftime('%Y%m%dT%H%M%SZ')}-{raw_hash[:12]}",
        "source": "OpenStreetMap",
        "provider": "Overpass API",
        "endpoint": endpoint,
        "retrieved_at": retrieved_iso,
        "source_timestamp": osm3s.get("timestamp_osm_base"),
        "query": query,
        "query_sha256": query_hash,
        "area_of_interest_wgs84": bbox.as_dict(),
        "requested_place_names": list(place_names),
        "candidate_feature_count": len(features),
        "raw_response_sha256": raw_hash,
        "raw_response_bytes": len(raw),
        "element_count": len(document["elements"]),
        "licence": "Open Database License (ODbL) 1.0",
        "attribution": "© OpenStreetMap contributors",
        "attribution_url": "https://www.openstreetmap.org/copyright",
        "collector": "Tessellatum Foundry exact-name Overpass place adapter",
        "coverage_notes": [
            "Only exact normalized Gazette place references within the supplied bounded area were queried.",
            "Ways and relations are represented by Overpass center points for candidate review only.",
            "No candidate is selected or approved automatically; identity and anchor decisions remain human-controlled.",
            "A missing result is not evidence that a place does not exist.",
            "OSM describes its database at acquisition time, not verified real-world conditions.",
        ],
    }
    return {
        "acquisition": acquisition,
        "feature_collection": {
            "type": "FeatureCollection",
            "name": "osm_gazette_place_candidates",
            "features": features,
            "source": {
                "acquisition_id": acquisition["acquisition_id"],
                "source": "OpenStreetMap",
                "retrieved_at": retrieved_iso,
                "source_timestamp": acquisition["source_timestamp"],
                "coordinate_reference_system": "EPSG:4326",
            },
        },
        "raw_response": raw,
    }
