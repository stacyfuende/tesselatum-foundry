from __future__ import annotations

import pytest

from tessellatum_foundry.planning.spatial_operations import (
    SpatialOperationPlanningError,
    plan_vector_buffer,
)


def _nairobi_points():
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "site-1",
            "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
            "properties": {"name": "Nairobi"},
        }],
    }


def test_geographic_nairobi_buffer_selects_utm_and_builds_reproject_buffer_reproject_plan():
    plan = plan_vector_buffer(
        _nairobi_points(), input_crs="EPSG:4326", distance=500, unit="metres"
    )
    assert plan["measurement_crs"] == {"authority": "EPSG", "code": "32737"}
    assert [step["operation"] for step in plan["execution_steps"]] == [
        "vector.reproject", "vector.buffer", "vector.reproject"
    ]
    assert plan["execution_steps"][1]["parameters"] == {"distance": 500.0, "unit": "metre"}
    assert plan["output_crs"] == {"authority": "EPSG", "code": "4326"}
    assert plan["execution_status"] == "planned_not_executed"
    assert plan["human_review"]["required_before_execution"] is False


def test_projected_input_retains_crs_and_converts_distance_units():
    plan = plan_vector_buffer(
        _nairobi_points_projected(), input_crs="EPSG:32737", distance=1, unit="kilometres"
    )
    assert plan["measurement_crs"] == {"authority": "EPSG", "code": "32737"}
    assert plan["execution_steps"][0]["parameters"]["distance"] == pytest.approx(1000)
    assert plan["execution_steps"][0]["parameters"]["unit"] == "metre"


def _nairobi_points_projected():
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [260000, 9857000]},
            "properties": {},
        }],
    }


def test_rejects_extent_spanning_multiple_utm_zones_instead_of_guessing():
    collection = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[35.0, -1.0], [42.0, -1.0]]},
            "properties": {},
        }],
    }
    with pytest.raises(SpatialOperationPlanningError, match="single-zone"):
        plan_vector_buffer(collection, input_crs="EPSG:4326", distance=100, unit="m")


def test_rejects_unknown_units_and_missing_crs():
    with pytest.raises(SpatialOperationPlanningError, match="Unsupported distance unit"):
        plan_vector_buffer(_nairobi_points(), input_crs="EPSG:4326", distance=100, unit="furlongs")
    with pytest.raises(SpatialOperationPlanningError, match="missing or unresolvable"):
        plan_vector_buffer(_nairobi_points(), input_crs=None, distance=100)


def test_rejects_zero_and_non_finite_distances():
    for distance in (0, float("nan"), float("inf")):
        with pytest.raises(SpatialOperationPlanningError):
            plan_vector_buffer(_nairobi_points(), input_crs="EPSG:4326", distance=distance)
