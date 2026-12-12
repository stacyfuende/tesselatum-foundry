"""Professional-default planning for common conversational spatial operations.

This module plans a safe vector.buffer workflow. It does not execute a Run:
execution remains with the registered Foundry capability/worker pipeline.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from pyproj import CRS
from pyproj.aoi import AreaOfInterest
from pyproj.database import query_utm_crs_info


class SpatialOperationPlanningError(ValueError):
    """Raised when a spatial operation cannot be planned without guessing."""


_LINEAR_UNITS_TO_METRES = {
    "m": 1.0,
    "meter": 1.0,
    "meters": 1.0,
    "metre": 1.0,
    "metres": 1.0,
    "km": 1000.0,
    "kilometer": 1000.0,
    "kilometers": 1000.0,
    "kilometre": 1000.0,
    "kilometres": 1000.0,
    "ft": 0.3048,
    "foot": 0.3048,
    "feet": 0.3048,
    "us survey foot": 1200.0 / 3937.0,
}


def _coordinates(value: Any):
    if isinstance(value, (list, tuple)):
        if len(value) >= 2 and all(
            isinstance(part, (int, float)) and not isinstance(part, bool)
            for part in value[:2]
        ):
            yield float(value[0]), float(value[1])
        else:
            for child in value:
                yield from _coordinates(child)


def _feature_bounds(feature_collection: Mapping[str, Any]) -> tuple[float, float, float, float]:
    if feature_collection.get("type") != "FeatureCollection":
        raise SpatialOperationPlanningError("Input must be a GeoJSON FeatureCollection.")
    features = feature_collection.get("features")
    if not isinstance(features, list) or not features:
        raise SpatialOperationPlanningError("Input FeatureCollection must not be empty.")
    points = []
    for index, feature in enumerate(features):
        if not isinstance(feature, Mapping) or not isinstance(feature.get("geometry"), Mapping):
            raise SpatialOperationPlanningError(f"Feature {index} has no geometry object.")
        points.extend(_coordinates(feature["geometry"].get("coordinates")))
    if not points:
        raise SpatialOperationPlanningError("Input contains no coordinate pairs.")
    if any(not math.isfinite(x) or not math.isfinite(y) for x, y in points):
        raise SpatialOperationPlanningError("Input coordinates must be finite.")
    return (
        min(point[0] for point in points),
        min(point[1] for point in points),
        max(point[0] for point in points),
        max(point[1] for point in points),
    )


def _unit_key(value: str) -> str:
    return " ".join(value.strip().lower().replace("_", " ").split())


def _linear_unit_factor(value: str) -> float:
    try:
        return _LINEAR_UNITS_TO_METRES[_unit_key(value)]
    except KeyError as error:
        raise SpatialOperationPlanningError(
            f"Unsupported distance unit {value!r}; use metres, kilometres or feet."
        ) from error


def _select_utm_crs(bounds: tuple[float, float, float, float]) -> CRS:
    west, south, east, north = bounds
    if west < -180 or east > 180 or south < -80 or north > 84:
        raise SpatialOperationPlanningError(
            "Automatic UTM selection is limited to non-polar WGS84 extents."
        )
    if east - west > 5.5:
        raise SpatialOperationPlanningError(
            "Input spans too much longitude for an automatic single-zone UTM buffer."
        )
    try:
        candidates = query_utm_crs_info(
            datum_name="WGS 84",
            area_of_interest=AreaOfInterest(west, south, east, north),
        )
    except Exception as error:
        raise SpatialOperationPlanningError("Could not resolve a suitable UTM CRS.") from error
    covering = [
        item for item in candidates
        if item.area_of_use is not None
        and item.area_of_use.west <= west
        and item.area_of_use.east >= east
        and item.area_of_use.south <= south
        and item.area_of_use.north >= north
    ]
    if len(covering) != 1:
        raise SpatialOperationPlanningError(
            "The input extent does not fit exactly one WGS84 UTM zone. "
            "Choose a measurement CRS explicitly."
        )
    selected = covering[0]
    return CRS.from_authority(selected.auth_name, selected.code)


def plan_vector_buffer(
    feature_collection: Mapping[str, Any],
    *,
    input_crs: Any,
    distance: float,
    unit: str = "metres",
) -> dict[str, Any]:
    """Plan a buffer with safe CRS/unit defaults and explicit assumptions.

    Geographic inputs are routed through one covering WGS84 UTM zone, then
    reprojected back to their original CRS for convenient map display. Projected
    inputs retain their CRS and distances are converted to its native axis unit.
    """
    if isinstance(distance, bool) or not isinstance(distance, (int, float)):
        raise SpatialOperationPlanningError("Buffer distance must be numeric.")
    if not math.isfinite(float(distance)) or distance <= 0:
        raise SpatialOperationPlanningError("Buffer distance must be greater than zero.")
    requested_unit = _linear_unit_factor(unit)
    try:
        source = CRS.from_user_input(input_crs)
    except Exception as error:
        raise SpatialOperationPlanningError("Input CRS is missing or unresolvable.") from error
    if not source.is_geographic and not source.is_projected:
        raise SpatialOperationPlanningError(
            "Buffer planning requires a geographic or projected input CRS."
        )

    bounds = _feature_bounds(feature_collection)
    source_ref = source.to_authority(min_confidence=100)
    if source_ref is None:
        raise SpatialOperationPlanningError(
            "Input CRS has no unambiguous authority identifier; declare a CRS explicitly."
        )
    source_declaration = {"authority": source_ref[0], "code": source_ref[1]}

    if source.is_geographic:
        measurement = _select_utm_crs(bounds)
        target_ref = measurement.to_authority(min_confidence=100)
        if target_ref is None:
            raise SpatialOperationPlanningError("Selected measurement CRS has no authority code.")
        measurement_declaration = {"authority": target_ref[0], "code": target_ref[1]}
        axis_unit = measurement.axis_info[0].unit_name
        axis_factor = measurement.axis_info[0].unit_conversion_factor
        if not axis_factor or not math.isfinite(axis_factor):
            raise SpatialOperationPlanningError("Selected CRS has no usable linear axis unit.")
        native_distance = float(distance) * requested_unit / axis_factor
        steps = [
            {
                "operation": "vector.reproject",
                "capability_version": "1.0.0",
                "parameters": {"target_crs": measurement_declaration},
                "purpose": "Transform geographic coordinates into a local projected measurement CRS.",
            },
            {
                "operation": "vector.buffer",
                "capability_version": "1.0.0",
                "parameters": {"distance": native_distance, "unit": axis_unit},
                "purpose": "Construct the planar buffer using the requested ground distance.",
            },
            {
                "operation": "vector.reproject",
                "capability_version": "1.0.0",
                "parameters": {"target_crs": source_declaration},
                "purpose": "Return the result to the input CRS for map display and interoperability.",
            },
        ]
        assumptions = [
            "A single WGS84 UTM zone covers the full input extent.",
            "UTM is suitable for this local-scale distance operation.",
            "The buffer is planar in the selected projected CRS.",
            "The output is transformed back to the input CRS after buffering.",
        ]
        measurement_method = "automatic_single_zone_wgs84_utm"
    else:
        axes = source.axis_info[:2]
        if len(axes) != 2 or not axes[0].unit_conversion_factor or not axes[1].unit_conversion_factor:
            raise SpatialOperationPlanningError("Projected CRS does not expose two linear axis units.")
        if not math.isclose(
            axes[0].unit_conversion_factor, axes[1].unit_conversion_factor, rel_tol=1e-12
        ):
            raise SpatialOperationPlanningError("Projected CRS horizontal axes use different units.")
        axis_unit = axes[0].unit_name
        native_distance = float(distance) * requested_unit / axes[0].unit_conversion_factor
        measurement_declaration = source_declaration
        steps = [{
            "operation": "vector.buffer",
            "capability_version": "1.0.0",
            "parameters": {"distance": native_distance, "unit": axis_unit},
            "purpose": "Buffer directly in the input projected CRS using its native linear units.",
        }]
        assumptions = [
            "The declared projected CRS is appropriate for the input extent and measurement purpose.",
            "The buffer is planar in the input CRS.",
        ]
        measurement_method = "input_projected_crs"

    return {
        "intent": "vector.buffer",
        "capability_version": "1.0.0",
        "input_crs": source_declaration,
        "measurement_crs": measurement_declaration,
        "requested_distance": {"value": float(distance), "unit": unit},
        "execution_steps": steps,
        "output_crs": source_declaration,
        "defaults": {
            "quad_segs": 8,
            "cap_style": "round",
            "join_style": "round",
            "mitre_limit": 5.0,
            "single_sided": False,
        },
        "measurement_method": measurement_method,
        "input_bounds": {
            "xmin": bounds[0], "ymin": bounds[1], "xmax": bounds[2], "ymax": bounds[3]
        },
        "assumptions": assumptions,
        "human_review": {
            "required_before_execution": False,
            "reason": "Standard local buffer with an unambiguous extent and CRS.",
            "review_triggers": [
                "Input spans multiple UTM zones or a polar region.",
                "The source CRS or its suitability is uncertain.",
                "The requested distance or units are ambiguous.",
                "The buffer has legal, safety-critical or policy significance.",
            ],
        },
        "execution_status": "planned_not_executed",
    }
