"""Small-volume, source-backed OSM place discovery using Nominatim.

This adapter is intentionally for individual route reconstruction jobs, not bulk
geocoding. It preserves the original response and returns every ranked candidate
so downstream review can resolve ambiguity instead of silently trusting a match.
"""
from __future__ import annotations

import hashlib
import json
import math
import urllib.parse
import urllib.request
import time
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

DEFAULT_NOMINATIM_ENDPOINT = "https://nominatim.openstreetmap.org/search"
DEFAULT_USER_AGENT = "TessellatumFoundry/0.1 (https://github.com/Tessellatum-Inc)"
MAX_PLACE_NAMES = 30
MAX_CANDIDATES_PER_NAME = 8
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_CACHE_TTL_SECONDS = 24 * 60 * 60
_PROCESS_CACHE: dict[str, tuple[float, bytes]] = {}


class NominatimAcquisitionError(RuntimeError):
    """Raised when a place lookup cannot be trusted."""


@dataclass(frozen=True)
class PlaceLookup:
    name: str
    candidates: tuple[dict[str, Any], ...]
    raw_response: bytes


@dataclass(frozen=True)
class PlaceDiscovery:
    acquisition: dict[str, Any]
    feature_collection: dict[str, Any]
    raw_response: bytes


Transport = Callable[[str, float, str], bytes]


def _http_transport(url: str, timeout: float, user_agent: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": user_agent, "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(MAX_RESPONSE_BYTES + 1)


def _validate_names(names: list[str]) -> list[str]:
    if not isinstance(names, list) or not 1 <= len(names) <= MAX_PLACE_NAMES:
        raise ValueError(f"Place discovery requires 1–{MAX_PLACE_NAMES} names.")
    result: list[str] = []
    seen: set[str] = set()
    for name in names:
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 200:
            raise ValueError("Every place name must be a non-empty string of at most 200 characters.")
        clean = " ".join(name.split())
        key = clean.casefold()
        if key not in seen:
            result.append(clean)
            seen.add(key)
    return result


def _candidate(name: str, item: dict[str, Any], rank: int) -> dict[str, Any] | None:
    try:
        lon, lat = float(item["lon"]), float(item["lat"])
    except (KeyError, TypeError, ValueError):
        return None
    if not math.isfinite(lon) or not math.isfinite(lat) or not -180 <= lon <= 180 or not -90 <= lat <= 90:
        return None
    osm_type = item.get("osm_type")
    osm_id = item.get("osm_id")
    if osm_type not in {"node", "way", "relation"} or isinstance(osm_id, bool) or not isinstance(osm_id, int) or osm_id <= 0:
        return None
    try:
        importance = float(item.get("importance", 0))
    except (TypeError, ValueError):
        importance = 0.0
    if not math.isfinite(importance):
        importance = 0.0
    return {
        "type": "Feature",
        "id": f"nominatim/{osm_type}/{osm_id}",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {
            "name": name,
            "matched_name": item.get("name") or item.get("display_name") or name,
            "display_name": item.get("display_name") or "",
            "source": "OpenStreetMap Nominatim",
            "source_uri": f"https://www.openstreetmap.org/{osm_type}/{osm_id}",
            "source_id": f"{osm_type}/{osm_id}",
            "source_rank": rank,
            "importance": importance,
            "osm_type": osm_type,
            "osm_id": osm_id,
            "category": item.get("category"),
            "feature_type": item.get("type"),
            "licence": "ODbL-1.0",
            "attribution": "© OpenStreetMap contributors",
            "candidate_status": "unreviewed",
        },
    }


def build_search_url(name: str, *, country_codes: str | None = None, limit: int = MAX_CANDIDATES_PER_NAME, endpoint: str = DEFAULT_NOMINATIM_ENDPOINT) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("A place name is required.")
    if not isinstance(endpoint, str) or not endpoint.startswith("https://"):
        raise ValueError("Nominatim endpoint must use HTTPS.")
    if not 1 <= limit <= MAX_CANDIDATES_PER_NAME:
        raise ValueError("Candidate limit is outside the supported range.")
    if country_codes is not None and (
        not isinstance(country_codes, str)
        or not country_codes
        or any(not (part.isalpha() and len(part) == 2) for part in country_codes.split(","))
    ):
        raise ValueError("Country codes must be comma-separated ISO 3166-1 alpha-2 codes.")
    params = {
        "q": " ".join(name.split()),
        "format": "jsonv2",
        "addressdetails": "1",
        "namedetails": "1",
        "extratags": "1",
        "limit": str(limit),
    }
    if country_codes:
        params["countrycodes"] = country_codes.lower()
    return endpoint + "?" + urllib.parse.urlencode(params)


def discover_named_places(
    names: list[str],
    *,
    country_codes: str | None = None,
    endpoint: str = DEFAULT_NOMINATIM_ENDPOINT,
    timeout: float = 20.0,
    user_agent: str = DEFAULT_USER_AGENT,
    transport: Transport | None = None,
    retrieved_at: datetime | None = None,
    min_request_interval: float = 1.1,
    sleep: Callable[[float], None] = time.sleep,
    cache: MutableMapping[str, tuple[float, bytes]] | None = None,
) -> PlaceDiscovery:
    """Look up a small set of named places and preserve all ranked candidates.

    One request is made per distinct place name. The caller must cache repeated
    jobs and respect the public Nominatim usage policy; do not use this adapter
    for bulk imports or high-volume batch geocoding.
    """
    clean_names = _validate_names(names)
    if not isinstance(endpoint, str) or not endpoint.startswith("https://"):
        raise ValueError("Nominatim endpoint must use HTTPS.")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= timeout <= 60:
        raise ValueError("Nominatim timeout must be between 1 and 60 seconds.")
    if not isinstance(user_agent, str) or "TessellatumFoundry" not in user_agent:
        raise ValueError("A descriptive TessellatumFoundry User-Agent is required.")
    if retrieved_at is not None and retrieved_at.tzinfo is None:
        raise ValueError("retrieved_at must be timezone-aware.")

    if isinstance(min_request_interval, bool) or not isinstance(min_request_interval, (int, float)) or min_request_interval < 1.0:
        raise ValueError("Nominatim requests must be spaced at least one second apart.")
    requester = transport or _http_transport
    response_cache = cache if cache is not None else (_PROCESS_CACHE if transport is None else {})
    raw_responses: list[dict[str, Any]] = []
    features: list[dict[str, Any]] = []
    unresolved: list[str] = []
    last_request_at: float | None = None
    for name in clean_names:
        url = build_search_url(name, country_codes=country_codes, endpoint=endpoint)
        cached = response_cache.get(url)
        now = time.monotonic()
        if cached and now - cached[0] <= _CACHE_TTL_SECONDS:
            raw = cached[1]
        else:
            if last_request_at is not None:
                wait = float(min_request_interval) - (now - last_request_at)
                if wait > 0:
                    sleep(wait)
            try:
                raw = requester(url, float(timeout), user_agent)
            except Exception as error:
                raise NominatimAcquisitionError("Nominatim place lookup failed.") from error
            last_request_at = time.monotonic()
            if isinstance(raw, bytes) and len(raw) <= MAX_RESPONSE_BYTES:
                response_cache[url] = (last_request_at, raw)
        if not isinstance(raw, bytes) or len(raw) > MAX_RESPONSE_BYTES:
            raise NominatimAcquisitionError("Nominatim response is missing or exceeds the size limit.")
        try:
            document = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise NominatimAcquisitionError("Nominatim returned invalid JSON.") from error
        if not isinstance(document, list):
            raise NominatimAcquisitionError("Nominatim response must be a candidate list.")
        raw_responses.append({"requested_name": name, "response": document})
        count_before = len(features)
        for rank, item in enumerate(document, start=1):
            if isinstance(item, dict):
                feature = _candidate(name, item, rank)
                if feature is not None:
                    features.append(feature)
        if len(features) == count_before:
            unresolved.append(name)

    raw_bytes = json.dumps(
        raw_responses, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    retrieved = retrieved_at or datetime.now(UTC)
    if retrieved.tzinfo is None:
        raise ValueError("retrieved_at must be timezone-aware.")
    retrieved_iso = retrieved.astimezone(UTC).isoformat()
    acquisition = {
        "acquisition_id": "osm-nominatim-" + hashlib.sha256(raw_bytes).hexdigest()[:16],
        "source": "OpenStreetMap",
        "provider": "Nominatim",
        "endpoint": endpoint,
        "retrieved_at": retrieved_iso,
        "requested_place_names": clean_names,
        "country_codes": country_codes.lower() if country_codes else None,
        "candidate_feature_count": len(features),
        "unresolved_place_names": unresolved,
        "raw_response_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "raw_response_bytes": len(raw_bytes),
        "licence": "Open Database License (ODbL) 1.0",
        "attribution": "© OpenStreetMap contributors",
        "attribution_url": "https://www.openstreetmap.org/copyright",
        "usage_notes": [
            "Individual route-job lookups only; not suitable for bulk geocoding.",
            "All returned matches are candidates and require review before route approval.",
            "Nominatim ranking is relevance evidence, not proof of identity or operational access.",
        ],
    }
    collection = {
        "type": "FeatureCollection",
        "name": "nominatim_place_candidates",
        "features": features,
        "source": {
            "provider": "Nominatim",
            "retrieved_at": retrieved_iso,
            "coordinate_reference_system": "EPSG:4326",
        },
    }
    return PlaceDiscovery(acquisition, collection, raw_bytes)
