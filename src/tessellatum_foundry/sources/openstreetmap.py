"""Bounded, provenance-preserving OpenStreetMap Overpass acquisition.

This adapter acquires current OSM road ways and restriction relations for a
small, explicit WGS84 bounding box. It does not infer legal access or approve
network topology. Raw response bytes are returned for durable archival.
"""
from __future__ import annotations

import hashlib
import json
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
