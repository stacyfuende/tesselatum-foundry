from __future__ import annotations

from copy import deepcopy

from tessellatum_foundry.validation.network_route import inspect_network_route_output

STOPS = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "id": "A",
            "geometry": {"type": "Point", "coordinates": [36.8, -1.3]},
            "properties": {},
        },
        {
            "type": "Feature",
            "id": "B",
            "geometry": {"type": "Point", "coordinates": [36.9, -1.2]},
            "properties": {},
        },
        {
            "type": "Feature",
            "id": "C",
            "geometry": {"type": "Point", "coordinates": [37.0, -1.1]},
            "properties": {},
        },
    ],
}
ROUTE = {
    "type": "FeatureCollection",
    "features": [{
        "type": "Feature",
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [36.8, -1.3], [36.85, -1.25], [36.9, -1.2],
                [36.95, -1.25], [37.0, -1.1],
            ],
        },
        "properties": {},
    }],
}
LEGS = {
    "type": "NetworkRouteLegCollection",
    "legs": [
        {
            "sequence": 0, "from_stop_id": "A", "to_stop_id": "B",
            "distance_m": 15000, "duration_s": 1800,
        },
        {
            "sequence": 1, "from_stop_id": "B", "to_stop_id": "C",
            "distance_m": 16000, "duration_s": 1900,
        },
    ],
}


def inspect(stops=STOPS, route=ROUTE, legs=LEGS, **kwargs):
    return inspect_network_route_output(
        input_stops=stops,
        route_feature_collection=route,
        legs_collection=legs,
        **kwargs,
    )


def test_route_critic_accepts_complete_ordered_route():
    result = inspect()
    assert result.passed
    assert result.geometry_types == ("LineString",)
    assert result.total_distance_m == 31000
    assert result.total_duration_s == 3700


def test_route_critic_rejects_missing_or_reordered_legs():
    changed = deepcopy(LEGS)
    changed["legs"].reverse()
    result = inspect(legs=changed)
    assert not result.passed
    assert any(f.code == "network_route.legs" and f.status == "failed" for f in result.findings)


def test_route_critic_rejects_missing_stop_and_wrong_leg_cardinality():
    changed = deepcopy(LEGS)
    changed["legs"].pop()
    result = inspect(legs=changed)
    assert not result.passed


def test_route_critic_rejects_wrong_geometry_endpoints():
    changed = deepcopy(ROUTE)
    changed["features"][0]["geometry"]["coordinates"][0] = [36.7, -1.4]
    result = inspect(route=changed)
    assert not result.passed
    assert any(
        f.code == "network_route.stop_endpoints" and f.status == "failed"
        for f in result.findings
    )


def test_route_critic_rejects_invalid_metrics_and_enforces_constraints():
    changed = deepcopy(LEGS)
    changed["legs"][0]["distance_m"] = float("nan")
    assert not inspect(legs=changed).passed
    assert not inspect(max_route_distance_m=1000).passed
    assert not inspect(max_route_duration_s=100).passed


def test_route_critic_supports_round_trip_leg_closure():
    stops = {"type": "FeatureCollection", "features": STOPS["features"][:2]}
    legs = {"type": "NetworkRouteLegCollection", "legs": [
        {
            "sequence": 0, "from_stop_id": "A", "to_stop_id": "B",
            "distance_m": 1000, "duration_s": 100,
        },
        {
            "sequence": 1, "from_stop_id": "B", "to_stop_id": "A",
            "distance_m": 1100, "duration_s": 110,
        },
    ]}
    route = {"type": "FeatureCollection", "features": [{
        "type": "Feature",
        "geometry": {
            "type": "LineString",
            "coordinates": [[36.8, -1.3], [36.9, -1.2], [36.8, -1.3]],
        },
        "properties": {},
    }]}
    result = inspect(stops=stops, route=route, legs=legs, round_trip=True)
    assert result.passed


def test_route_critic_fails_closed_for_unresolvable_crs():
    result = inspect(actual_crs="not-a-real-coordinate-reference-system")
    assert not result.passed
    assert any(
        finding.code == "network_route.crs_wgs84" and finding.status == "failed"
        for finding in result.findings
    )


def test_route_critic_rejects_geometry_that_skips_an_intermediate_stop():
    changed = deepcopy(ROUTE)
    changed["features"][0]["geometry"]["coordinates"] = [
        [36.8, -1.3],
        [36.95, -1.25],
        [37.0, -1.1],
    ]
    result = inspect(route=changed)
    assert not result.passed
    assert any(
        finding.code == "network_route.stops_on_geometry"
        and finding.status == "failed"
        for finding in result.findings
    )


def test_route_critic_rejects_disconnected_multiline_parts():
    changed = deepcopy(ROUTE)
    changed["features"][0]["geometry"] = {
        "type": "MultiLineString",
        "coordinates": [
            [[36.8, -1.3], [36.9, -1.2]],
            [[37.0, -1.1], [37.1, -1.0]],
        ],
    }
    result = inspect(route=changed)
    assert not result.passed
    assert any(
        finding.code == "network_route.geometry_continuity"
        and finding.status == "failed"
        for finding in result.findings
    )



def test_route_critic_resolves_foundry_authority_code_crs_objects():
    result = inspect(
        expected_crs={"authority": "EPSG", "code": 4326},
        actual_crs={"authority": "EPSG", "code": 4326},
    )
    assert result.passed



def test_route_critic_rejects_arbitrarily_large_integer_coordinates_without_crashing():
    changed = deepcopy(STOPS)
    changed["features"][1]["geometry"]["coordinates"][0] = 10**10000
    result = inspect(stops=changed)
    assert not result.passed
    assert any(
        finding.code == "network_route.input_stops" and finding.status == "failed"
        for finding in result.findings
    )


def test_route_critic_rejects_arbitrarily_large_integer_leg_metrics_without_crashing():
    changed = deepcopy(LEGS)
    changed["legs"][0]["distance_m"] = 10**10000
    result = inspect(legs=changed)
    assert not result.passed
