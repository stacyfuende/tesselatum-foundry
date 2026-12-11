"""Independent semantic critic for network.route@1.0.0 outputs."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pyproj import CRS, Geod
from pyproj.exceptions import CRSError
from shapely.errors import GEOSException
from shapely.geometry import Point, shape

from .output import OutputFinding

_GEOD = Geod(ellps="WGS84")
_ROUTE_TYPES = {"LineString", "MultiLineString"}


@dataclass(frozen=True)
class NetworkRouteInspection:
    """Independent findings for route geometry and ordered leg metrics."""

    geometry_types: tuple[str, ...]
    total_distance_m: float | None
    total_duration_s: float | None
    findings: tuple[OutputFinding, ...]

    @property
    def passed(self) -> bool:
        return bool(self.findings) and all(
            finding.status == "passed" for finding in self.findings
        )


def _resolve_crs(value: Any) -> CRS:
    if isinstance(value, Mapping):
        if "authority" in value and "code" in value:
            return CRS.from_authority(str(value["authority"]), str(value["code"]))
        if "wkt2" in value:
            return CRS.from_wkt(value["wkt2"])
        raise ValueError("CRS declaration must contain authority/code or WKT2.")
    return CRS.from_user_input(value)


def _finite_number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _point_coordinates(feature: Mapping[str, Any], index: int) -> tuple[float, float]:
    geometry = feature.get("geometry")
    if not isinstance(geometry, Mapping) or geometry.get("type") != "Point":
        raise ValueError(f"Input stop at index {index} must be a Point.")
    coordinates = geometry.get("coordinates")
    if (
        not isinstance(coordinates, (list, tuple))
        or len(coordinates) != 2
        or not all(_finite_number(value) for value in coordinates)
    ):
        raise ValueError(f"Input stop at index {index} must have finite 2D coordinates.")
    longitude, latitude = coordinates
    if not -180 <= longitude <= 180 or not -90 <= latitude <= 90:
        raise ValueError(f"Input stop at index {index} is outside WGS84 coordinate bounds.")
    return float(longitude), float(latitude)


def _geometry_endpoints(geometry: Any) -> tuple[tuple[float, float], tuple[float, float]]:
    if geometry.geom_type == "LineString":
        coordinates = list(geometry.coords)
        return tuple(coordinates[0][:2]), tuple(coordinates[-1][:2])
    parts = list(geometry.geoms)
    if not parts or any(part.geom_type != "LineString" or part.is_empty for part in parts):
        raise ValueError("MultiLineString must contain non-empty LineString parts.")
    first = list(parts[0].coords)[0]
    last = list(parts[-1].coords)[-1]
    return tuple(first[:2]), tuple(last[:2])


def _distance_m(left: tuple[float, float], right: tuple[float, float]) -> float:
    _, _, distance = _GEOD.inv(left[0], left[1], right[0], right[1])
    return abs(float(distance))

def _ordered_stops_match_route(
    geometry: Any,
    stop_coordinates: list[tuple[float, float]],
    tolerance_m: float,
) -> bool:
    """Require each requested stop to occur along the route in visit order."""
    parts = [geometry] if geometry.geom_type == "LineString" else list(geometry.geoms)
    part_lengths = [_GEOD.geometry_length(part) for part in parts]
    cumulative_lengths: list[float] = []
    cumulative = 0.0
    for length in part_lengths:
        cumulative_lengths.append(cumulative)
        cumulative += length

    previous_measure = -1.0
    for coordinate in stop_coordinates:
        point = Point(coordinate)
        candidates: list[tuple[float, float]] = []
        for part, part_length, offset in zip(parts, part_lengths, cumulative_lengths):
            fraction = part.project(point, normalized=True)
            nearest = part.interpolate(fraction, normalized=True)
            nearest_coordinates = (float(nearest.x), float(nearest.y))
            distance = _distance_m(coordinate, nearest_coordinates)
            measure = offset + fraction * part_length
            if distance <= tolerance_m and measure >= previous_measure - 0.01:
                candidates.append((measure, distance))
        if not candidates:
            return False
        previous_measure = min(candidates, key=lambda item: (item[0], item[1]))[0]
    return True


def _multiline_parts_are_connected(geometry: Any, tolerance_m: float) -> bool:
    if geometry.geom_type != "MultiLineString":
        return True
    parts = list(geometry.geoms)
    for left, right in zip(parts, parts[1:]):
        left_end = tuple(list(left.coords)[-1][:2])
        right_start = tuple(list(right.coords)[0][:2])
        if _distance_m(left_end, right_start) > tolerance_m:
            return False
    return True


def inspect_network_route_output(
    *,
    input_stops: Mapping[str, Any],
    route_feature_collection: Any,
    legs_collection: Any,
    expected_crs: Any = "EPSG:4326",
    actual_crs: Any = "EPSG:4326",
    round_trip: bool = False,
    max_route_distance_m: float | None = None,
    max_route_duration_s: float | None = None,
    endpoint_tolerance_m: float = 100.0,
) -> NetworkRouteInspection:
    """Check route output independently of the provider adapter.

    The legs payload is a NetworkRouteLegCollection object with a legs array.
    Each leg has sequence, from_stop_id, to_stop_id, distance_m and duration_s.
    """
    findings: list[OutputFinding] = []
    geometry_types: set[str] = set()
    tolerance_valid = _finite_number(endpoint_tolerance_m) and endpoint_tolerance_m >= 0
    total_distance: float | None = None
    total_duration: float | None = None

    def add(code: str, passed: bool, message: str, pointer: str) -> None:
        findings.append(OutputFinding(
            code=code,
            status="passed" if passed else "failed",
            severity="info" if passed else "error",
            message=message,
            json_pointer=pointer,
        ))

    try:
        expected = _resolve_crs(expected_crs)
        actual = _resolve_crs(actual_crs)
        crs_matches = (
            expected.is_geographic
            and actual.is_geographic
            and expected.equals(actual, ignore_axis_order=True)
            and expected.equals(CRS.from_epsg(4326), ignore_axis_order=True)
        )
        crs_message = "Route coordinates are declared and returned in WGS84 longitude/latitude."
    except (CRSError, TypeError, ValueError) as error:
        crs_matches = False
        crs_message = f"Route CRS could not be resolved: {error}"
    add("network_route.crs_wgs84", crs_matches, crs_message, "/spatial/crs")
    add(
        "network_route.endpoint_tolerance",
        tolerance_valid,
        "Endpoint snapping tolerance is finite and non-negative."
        if tolerance_valid
        else "Endpoint snapping tolerance must be finite and non-negative.",
        "/critic/endpoint_tolerance_m",
    )

    features = input_stops.get("features") if isinstance(input_stops, Mapping) else None
    valid_input = (
        isinstance(input_stops, Mapping)
        and input_stops.get("type") == "FeatureCollection"
        and isinstance(features, list)
        and 2 <= len(features) <= 50
    )
    stop_ids: list[str] = []
    stop_coordinates: list[tuple[float, float]] = []
    if valid_input:
        try:
            for index, feature in enumerate(features):
                if (
                    not isinstance(feature, Mapping)
                    or not isinstance(feature.get("id"), str)
                    or not feature["id"].strip()
                ):
                    raise ValueError(f"Input stop at index {index} requires a non-empty string id.")
                stop_ids.append(feature["id"])
                stop_coordinates.append(_point_coordinates(feature, index))
            if len(set(stop_ids)) != len(stop_ids):
                raise ValueError("Input stop identifiers must be unique.")
        except (TypeError, ValueError) as error:
            valid_input = False
            input_message = str(error)
        else:
            input_message = "Input contains 2–50 uniquely identified WGS84 Point stops."
    else:
        input_message = "Input must be a FeatureCollection containing 2–50 stop features."
    add("network_route.input_stops", valid_input, input_message, "/features")

    route_features = (
        route_feature_collection.get("features")
        if isinstance(route_feature_collection, Mapping)
        and route_feature_collection.get("type") == "FeatureCollection"
        else None
    )
    valid_route = isinstance(route_features, list) and len(route_features) == 1
    route_geometry = None
    if valid_route:
        feature = route_features[0]
        try:
            if not isinstance(feature, Mapping) or feature.get("type") != "Feature":
                raise ValueError("Route output must contain one GeoJSON Feature.")
            if not isinstance(feature.get("geometry"), Mapping):
                raise ValueError("Route feature must contain a geometry.")
            route_geometry = shape(feature["geometry"])
            geometry_types.add(route_geometry.geom_type)
            if route_geometry.geom_type not in _ROUTE_TYPES:
                raise ValueError("Route geometry must be a LineString or MultiLineString.")
            if route_geometry.is_empty or not route_geometry.is_valid:
                raise ValueError("Route geometry must be non-empty and valid.")
            if route_geometry.has_z:
                raise ValueError("Route geometry must be two-dimensional in v1.")
            coordinates = (
                list(route_geometry.coords)
                if route_geometry.geom_type == "LineString"
                else [coordinate for part in route_geometry.geoms for coordinate in part.coords]
            )
            if len(coordinates) < 2 or any(
                len(coordinate) < 2
                or not _finite_number(coordinate[0])
                or not _finite_number(coordinate[1])
                or not -180 <= coordinate[0] <= 180
                or not -90 <= coordinate[1] <= 90
                for coordinate in coordinates
            ):
                raise ValueError(
                    "Route geometry coordinates must be finite WGS84 longitude/latitude."
                )
            route_message = "Route is one valid, non-empty, 2D WGS84 network geometry."
        except (GEOSException, TypeError, ValueError, KeyError) as error:
            valid_route = False
            route_message = str(error)
    else:
        route_message = "Route output must contain exactly one Feature."
    add("network_route.geometry", valid_route, route_message, "/features")
    parts_connected = (
        valid_route
        and route_geometry is not None
        and tolerance_valid
        and _multiline_parts_are_connected(route_geometry, endpoint_tolerance_m)
    )
    add(
        "network_route.geometry_continuity",
        parts_connected,
        "MultiLineString parts are connected in declared route order."
        if parts_connected
        else "Route geometry parts are disconnected or cannot be checked.",
        "/features/0/geometry/coordinates",
    )

    stops_follow_route = (
        valid_input
        and valid_route
        and route_geometry is not None
        and tolerance_valid
        and _ordered_stops_match_route(
            route_geometry, stop_coordinates, endpoint_tolerance_m
        )
    )
    add(
        "network_route.stops_on_geometry",
        stops_follow_route,
        "Every requested stop occurs along the route geometry in visit order."
        if stops_follow_route
        else "One or more requested stops are absent from the route or appear out of order.",
        "/features/0/geometry",
    )

    legs = legs_collection.get("legs") if isinstance(legs_collection, Mapping) else None
    expected_leg_count = len(stop_ids) if round_trip else max(0, len(stop_ids) - 1)
    valid_legs = (
        isinstance(legs_collection, Mapping)
        and legs_collection.get("type") == "NetworkRouteLegCollection"
        and isinstance(legs, list)
        and len(legs) == expected_leg_count
        and valid_input
    )
    leg_message = "Leg collection contains exactly one ordered leg per requested traversal."
    if valid_legs:
        expected_pairs = [
            (stop_ids[index], stop_ids[(index + 1) % len(stop_ids)])
            for index in range(expected_leg_count)
        ]
        actual_pairs: list[tuple[str, str]] = []
        distances: list[float] = []
        durations: list[float] = []
        for index, leg in enumerate(legs):
            if not isinstance(leg, Mapping):
                valid_legs = False
                leg_message = f"Leg at index {index} must be an object."
                break
            pair = (leg.get("from_stop_id"), leg.get("to_stop_id"))
            actual_pairs.append(pair)
            if (
                isinstance(leg.get("sequence"), bool)
                or not isinstance(leg.get("sequence"), int)
                or leg.get("sequence") != index
            ):
                valid_legs = False
                leg_message = f"Leg at index {index} has an invalid sequence number."
                break
            if not _finite_number(leg.get("distance_m")) or leg["distance_m"] < 0:
                valid_legs = False
                leg_message = f"Leg at index {index} has an invalid distance_m value."
                break
            if not _finite_number(leg.get("duration_s")) or leg["duration_s"] < 0:
                valid_legs = False
                leg_message = f"Leg at index {index} has an invalid duration_s value."
                break
            distances.append(float(leg["distance_m"]))
            durations.append(float(leg["duration_s"]))
        if valid_legs and actual_pairs != expected_pairs:
            valid_legs = False
            leg_message = "Leg stop identifiers do not preserve the requested stop order."
        if valid_legs:
            total_distance = sum(distances)
            total_duration = sum(durations)
    add("network_route.legs", valid_legs, leg_message, "/legs")

    if valid_input and valid_route and route_geometry is not None:
        try:
            first, last = _geometry_endpoints(route_geometry)
            final_stop = stop_coordinates[0] if round_trip else stop_coordinates[-1]
            endpoint_match = (
                tolerance_valid
                and _distance_m(first, stop_coordinates[0]) <= endpoint_tolerance_m
                and _distance_m(last, final_stop) <= endpoint_tolerance_m
            )
            endpoint_message = (
                "Route geometry endpoints correspond to the first and final requested stops "
                "within the declared critic tolerance."
                if endpoint_match
                else (
                    "Route geometry endpoints do not correspond to the requested "
                    "first/final stops."
                )
            )
        except (ValueError, IndexError) as error:
            endpoint_match = False
            endpoint_message = str(error)
        add(
            "network_route.stop_endpoints",
            endpoint_match,
            endpoint_message,
            "/features/0/geometry",
        )

    constraints_valid = True
    constraint_messages: list[str] = []
    if max_route_distance_m is not None:
        if not _finite_number(max_route_distance_m) or max_route_distance_m <= 0:
            constraints_valid = False
            constraint_messages.append("Maximum route distance constraint is invalid.")
        elif total_distance is not None and total_distance > max_route_distance_m:
            constraints_valid = False
            constraint_messages.append("Route exceeds max_route_distance_m.")
    if max_route_duration_s is not None:
        if not _finite_number(max_route_duration_s) or max_route_duration_s <= 0:
            constraints_valid = False
            constraint_messages.append("Maximum route duration constraint is invalid.")
        elif total_duration is not None and total_duration > max_route_duration_s:
            constraints_valid = False
            constraint_messages.append("Route exceeds max_route_duration_s.")
    add(
        "network_route.hard_constraints",
        constraints_valid and (max_route_distance_m is None or total_distance is not None)
        and (max_route_duration_s is None or total_duration is not None),
        "; ".join(constraint_messages) or "All supplied hard route constraints are satisfied.",
        "/legs",
    )

    return NetworkRouteInspection(
        geometry_types=tuple(sorted(geometry_types)),
        total_distance_m=total_distance,
        total_duration_s=total_duration,
        findings=tuple(findings),
    )
