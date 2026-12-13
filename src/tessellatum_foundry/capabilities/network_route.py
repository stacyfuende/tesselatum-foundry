"""OpenRouteService adapter for network.route@1.0.0.

The adapter is deliberately transport-injectable: tests use a fake transport, while
runtime deployments supply an API key through secret configuration. Provider output
is normalized here; independent Foundry critics remain responsible for validation.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.parse import urlsplit

from tessellatum_foundry.execution.protocol import NetworkRouteWorkerResult
from .network_route_errors import NetworkRouteProviderError


@dataclass(frozen=True)
class NetworkRouteResult:
    """Provider-neutral route outputs and evidence about the provider execution."""

    route: dict[str, Any]
    legs: dict[str, Any]
    provenance: dict[str, Any]
    duration_ms: int


Transport = Callable[[str, dict[str, str], bytes, float], dict[str, Any]]

_PROFILE_MAP = {
    "car": "driving-car",
    "bicycle": "cycling-regular",
    "pedestrian": "foot-walking",
}


def _finite_number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        raise HTTPError(
            request.full_url,
            code,
            "Routing provider redirects are disabled.",
            headers,
            file_pointer,
        )


def _http_transport(
    url: str, headers: dict[str, str], body: bytes, timeout: float
) -> dict[str, Any]:
    request = Request(url, data=body, headers=headers, method="POST")
    opener = build_opener(_RejectRedirects())
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(16 * 1024 * 1024 + 1)
            if len(raw) > 16 * 1024 * 1024:
                raise NetworkRouteProviderError(
                    "provider_response_too_large", "Routing provider response exceeded 16 MiB."
                )
            payload = json.loads(raw.decode("utf-8"))
    except HTTPError as error:
        retryable = error.code in {408, 425, 429, 500, 502, 503, 504}
        code = "provider_rate_limited" if error.code == 429 else "provider_http_error"
        raise NetworkRouteProviderError(
            code,
            f"OpenRouteService returned HTTP {error.code}.",
            retryable=retryable,
        ) from error
    except TimeoutError as error:
        raise NetworkRouteProviderError(
            "provider_timeout", "OpenRouteService request timed out.", retryable=True
        ) from error
    except URLError as error:
        raise NetworkRouteProviderError(
            "provider_unavailable", "OpenRouteService could not be reached.", retryable=True
        ) from error
    except OSError as error:
        raise NetworkRouteProviderError(
            "provider_unavailable", "OpenRouteService transport failed.", retryable=True
        ) from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise NetworkRouteProviderError(
            "provider_invalid_response", "OpenRouteService returned invalid JSON."
        ) from error
    if not isinstance(payload, dict):
        raise NetworkRouteProviderError(
            "provider_invalid_response", "OpenRouteService response must be a JSON object."
        )
    return payload


class OpenRouteServiceAdapter:
    """Realize ordered network.route requests using OpenRouteService Directions."""

    provider_id = "openrouteservice"
    capability_id = "network.route"
    capability_version = "1.0.0"
    implementation_id = "network-route-openrouteservice"
    implementation_version = "1.0.0"
    worker_id = "openrouteservice-directions"
    worker_type = "remote"

    def __init__(
        self,
        *,
        api_key: str,
        transport: Transport = _http_transport,
        timeout_seconds: float = 30.0,
        base_url: str = "https://api.heigit.org/openrouteservice",
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("An OpenRouteService API key is required.")
        if not _finite_number(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be a finite positive number.")
        parsed_url = urlsplit(base_url)
        if (
            parsed_url.scheme != "https"
            or parsed_url.hostname != "api.heigit.org"
            or parsed_url.path != "/openrouteservice"
            or parsed_url.port not in {None, 443}
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.query
            or parsed_url.fragment
            or base_url.endswith("/")
        ):
            raise ValueError(
                 "base_url must use the official HeiGIT OpenRouteService HTTPS endpoint "
                "without credentials, a custom port, query, fragment, or trailing slash."
            )
        self._api_key = api_key
        self._transport = transport
        self._timeout_seconds = float(timeout_seconds)
        self._base_url = base_url

    def route(
        self,
        *,
        input_stops: Mapping[str, Any],
        parameters: Mapping[str, Any],
        request_id: str | None = None,
    ) -> NetworkRouteResult:
        """Request a complete route and normalize provider geometry and leg metrics."""
        started_at = time.monotonic()
        if not isinstance(input_stops, Mapping) or input_stops.get("type") != "FeatureCollection":
            raise NetworkRouteProviderError(
                "invalid_stops", "Stops input must be a GeoJSON FeatureCollection."
            )
        features = input_stops.get("features")
        if not isinstance(features, list) or not 2 <= len(features) <= 50:
            raise NetworkRouteProviderError(
                "invalid_stops", "Routing requires between 2 and 50 ordered stops."
            )
        if not isinstance(parameters, Mapping):
            raise NetworkRouteProviderError("invalid_parameters", "Parameters must be an object.")
        allowed = {
            "travel_profile", "objective", "round_trip",
            "max_route_distance_m", "max_route_duration_s",
        }
        if set(parameters) - allowed:
            raise NetworkRouteProviderError(
                "invalid_parameters", "Request contains unsupported network.route parameters."
            )
        profile = parameters.get("travel_profile", "car")
        objective = parameters.get("objective", "fastest")
        round_trip = parameters.get("round_trip", False)
        if not isinstance(profile, str) or profile not in _PROFILE_MAP:
            raise NetworkRouteProviderError(
                "unsupported_profile", f"Travel profile {profile!r} is not supported."
            )
        if not isinstance(objective, str) or objective not in {"fastest", "shortest"}:
            raise NetworkRouteProviderError(
                "unsupported_objective", f"Objective {objective!r} is not supported."
            )
        if not isinstance(round_trip, bool):
            raise NetworkRouteProviderError(
                "invalid_parameters", "round_trip must be a boolean."
            )
        for limit_name in ("max_route_distance_m", "max_route_duration_s"):
            if limit_name in parameters and (
                not _finite_number(parameters[limit_name]) or parameters[limit_name] <= 0
            ):
                raise NetworkRouteProviderError(
                    "invalid_parameters", f"{limit_name} must be a finite positive number."
                )

        stop_ids: list[str] = []
        coordinates: list[list[float]] = []
        for index, feature in enumerate(features):
            if (
                not isinstance(feature, Mapping)
                or not isinstance(feature.get("id"), str)
                or not feature["id"].strip()
            ):
                raise NetworkRouteProviderError(
                    "invalid_stops", f"Stop {index} requires a non-empty stable string id."
                )
            geometry = feature.get("geometry")
            point = geometry.get("coordinates") if isinstance(geometry, Mapping) else None
            if (
                not isinstance(geometry, Mapping)
                or geometry.get("type") != "Point"
                or not isinstance(point, (list, tuple))
                or len(point) != 2
                or not all(_finite_number(value) for value in point)
                or not -180 <= point[0] <= 180
                or not -90 <= point[1] <= 90
            ):
                raise NetworkRouteProviderError(
                    "invalid_stops", f"Stop {index} must be a 2D WGS84 Point."
                )
            stop_ids.append(feature["id"])
            coordinates.append([float(point[0]), float(point[1])])
        if len(set(stop_ids)) != len(stop_ids):
            raise NetworkRouteProviderError(
                "invalid_stops", "Stop identifiers must be unique."
            )
        if round_trip:
            coordinates.append(coordinates[0].copy())

        provider_profile = _PROFILE_MAP[profile]
        payload = {
            "coordinates": coordinates,
            "preference": objective,
            "units": "m",
            "instructions": True,
            "geometry": True,
            "extra_info": ["osmid"],
        }
        headers = {
            "Authorization": self._api_key,
            "Content-Type": "application/json",
            "Accept": "application/geo+json",
        }
        url = f"{self._base_url}/v2/directions/{provider_profile}/geojson"
        response = self._transport(
            url,
            headers,
            json.dumps(payload, allow_nan=False, separators=(",", ":")).encode("utf-8"),
            self._timeout_seconds,
        )
        if not isinstance(response, Mapping):
            raise NetworkRouteProviderError(
                "provider_invalid_response", "OpenRouteService response must be a JSON object."
            )
        if response.get("error"):
            error = response["error"]
            message = error.get("message") if isinstance(error, Mapping) else None
            raise NetworkRouteProviderError(
                "provider_rejected_request",
                str(message or "OpenRouteService rejected the routing request."),
            )

        route_features = response.get("features")
        if response.get("type") != "FeatureCollection" or not isinstance(route_features, list):
            raise NetworkRouteProviderError(
                "incomplete_route", "Provider response is not a GeoJSON FeatureCollection."
            )
        if len(route_features) != 1 or not isinstance(route_features[0], Mapping):
            raise NetworkRouteProviderError(
                "incomplete_route", "Provider did not return exactly one complete route."
            )
        provider_feature = route_features[0]
        geometry = provider_feature.get("geometry")
        if (
            not isinstance(geometry, Mapping)
            or geometry.get("type") not in {"LineString", "MultiLineString"}
            or not geometry.get("coordinates")
        ):
            raise NetworkRouteProviderError(
                "incomplete_route", "Provider route geometry is missing or unsupported."
            )
        properties = provider_feature.get("properties")
        segments = properties.get("segments") if isinstance(properties, Mapping) else None
        expected_legs = len(stop_ids) if round_trip else len(stop_ids) - 1

        # Some ORS-compatible deployments return route-level summary metrics but
        # omit the per-segment array for a simple two-stop route. A single-leg
        # request has an unambiguous mapping, so safely normalize its summary
        # into that one leg. Never distribute a multi-leg total across stops.
        if (
            (not isinstance(segments, list) or len(segments) != expected_legs)
            and expected_legs == 1
            and isinstance(properties, Mapping)
            and isinstance(properties.get("summary"), Mapping)
        ):
            summary = properties["summary"]
            if _finite_number(summary.get("distance")) and _finite_number(summary.get("duration")):
                segments = [{
                    "distance": summary["distance"],
                    "duration": summary["duration"],
                }]

        if not isinstance(segments, list) or len(segments) != expected_legs:
            segment_count = len(segments) if isinstance(segments, list) else None
            property_keys = (
                sorted(str(key) for key in properties)
                if isinstance(properties, Mapping)
                else []
            )
            raise NetworkRouteProviderError(
                "incomplete_route",
                "Provider route metrics do not match the requested legs "
                f"(expected {expected_legs}, received {segment_count}; "
                f"available route properties: {property_keys}).",
            )

        legs: list[dict[str, Any]] = []
        for index, segment in enumerate(segments):
            if not isinstance(segment, Mapping):
                raise NetworkRouteProviderError(
                    "incomplete_route", f"Provider leg {index} is malformed."
                )
            distance = segment.get("distance")
            duration = segment.get("duration")
            if (
                not _finite_number(distance)
                or distance < 0
                or not _finite_number(duration)
                or duration < 0
            ):
                raise NetworkRouteProviderError(
                    "incomplete_route", f"Provider leg {index} has invalid metrics."
                )
            legs.append({
                "sequence": index,
                "from_stop_id": stop_ids[index],
                "to_stop_id": stop_ids[(index + 1) % len(stop_ids)],
                "distance_m": float(distance),
                "duration_s": float(duration),
            })

        extras = properties.get("extras") if isinstance(properties, Mapping) else None
        osm_extra = extras.get("osmid") if isinstance(extras, Mapping) else None
        osm_values = osm_extra.get("values") if isinstance(osm_extra, Mapping) else None
        osm_way_ids: list[int] = []
        if isinstance(osm_values, list):
            for item in osm_values:
                if not isinstance(item, (list, tuple)) or len(item) != 3:
                    continue
                way_id = item[2]
                if isinstance(way_id, int) and not isinstance(way_id, bool) and way_id > 0:
                    osm_way_ids.append(way_id)
        osm_way_ids = list(dict.fromkeys(osm_way_ids))

        metadata = response.get("metadata")
        metadata = metadata if isinstance(metadata, Mapping) else {}
        query = metadata.get("query")
        query = query if isinstance(query, Mapping) else {}
        if query.get("profile") is not None and query.get("profile") != provider_profile:
            raise NetworkRouteProviderError(
                "provider_profile_mismatch",
                "Provider response metadata does not match the requested travel profile.",
            )
        if query.get("preference") is not None and query.get("preference") != objective:
            raise NetworkRouteProviderError(
                "provider_objective_mismatch",
                "Provider response metadata does not match the requested objective.",
            )
        engine = metadata.get("engine")
        engine = engine if isinstance(engine, Mapping) else {}
        return NetworkRouteResult(
            route={
                "type": "FeatureCollection",
                "features": [{
                    "type": "Feature",
                    "geometry": dict(geometry),
                    "properties": {},
                }],
            },
            legs={"type": "NetworkRouteLegCollection", "legs": legs},
            provenance={
                "provider_id": self.provider_id,
                "provider_profile": provider_profile,
                "foundry_run_id": request_id,
                "provider_response_request_id": query.get("id"),
                "provider_query_profile": query.get("profile"),
                "provider_query_preference": query.get("preference"),
                "provider_engine_version": engine.get("version"),
                "provider_engine_build_date": engine.get("build_date"),
                "provider_graph_date": engine.get("graph_date"),
                "provider_attribution": metadata.get("attribution"),
                "provider_response_timestamp": metadata.get("timestamp"),
                "travel_profile": profile,
                "objective": objective,
                "osm_way_ids": osm_way_ids,
                "osm_way_id_count": len(osm_way_ids),
            },
            duration_ms=max(0, int((time.monotonic() - started_at) * 1000)),
        )


    def execute(
        self,
        *,
        input_bytes: bytes,
        capability_version: str,
        parameters: dict[str, Any],
        request_id: str,
    ) -> NetworkRouteWorkerResult:
        """Adapt Foundry's immutable input bytes to the provider-neutral worker result."""
        if capability_version != self.capability_version:
            raise NetworkRouteProviderError(
                "unsupported_capability_version",
                f"Unsupported capability version: {capability_version!r}.",
            )
        try:
            input_stops = json.loads(input_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise NetworkRouteProviderError(
                "invalid_stops", "Stops Artifact must contain valid UTF-8 GeoJSON."
            ) from error
        if not isinstance(input_stops, dict):
            raise NetworkRouteProviderError(
                "invalid_stops", "Stops Artifact must contain a GeoJSON object."
            )
        result = self.route(
            input_stops=input_stops,
            parameters=parameters,
            request_id=request_id,
        )
        return NetworkRouteWorkerResult(
            route_feature_collection=result.route,
            legs_collection=result.legs,
            provenance=result.provenance,
            duration_ms=result.duration_ms,
        )
