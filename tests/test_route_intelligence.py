from tessellatum_foundry.route_intelligence import analyse_route_network


def _route(route_id, name, coordinates, stops):
    return {
        "id": route_id,
        "name": name,
        "line": {"type": "LineString", "coordinates": coordinates},
        "stops": stops,
    }


def test_route_network_reports_lengths_proximity_and_evidence_limits():
    routes = [
        _route(
            "a",
            "Central",
            [[36.8000, -1.2000], [36.8010, -1.2000]],
            [
                {"id": "a1", "name": "A1", "lat": "-1.2000", "lng": "36.8000", "time": ""},
                {"id": "a2", "name": "A2", "lat": "-1.2000", "lng": "36.8010", "time": ""},
            ],
        ),
        _route(
            "b",
            "Central",
            [[36.8000, -1.2001], [36.8010, -1.2001]],
            [
                {"id": "b1", "name": "B1", "lat": "-1.2001", "lng": "36.8000", "time": ""},
                {"id": "b2", "name": "B2", "lat": "-1.2001", "lng": "36.8010", "time": ""},
            ],
        ),
    ]

    report = analyse_route_network({"routes": routes}, run_id="run:test")

    assert report["run_id"] == "run:test"
    assert report["summary"]["route_count"] == 2
    assert report["summary"]["stop_observation_count"] == 4
    assert report["summary"]["duplicate_route_names"] == ["central"]
    assert report["summary"]["timed_stop_observations"] == 0
    assert report["summary"]["untimed_stop_observations"] == 4
    assert report["routes"][0]["length_m"] > 100
    assert report["route_relationships"][0]["minimum_separation_m"] < 25
    assert report["route_relationships"][0]["shorter_route_share_within_25m_pct"] == 100
    assert report["summary"]["transfer_proximity_candidates_at_50m"] == 4
    assert report["validation"]["status"] == "passed"
    assert any("No timetable" in note for note in report["method"]["limitations"])


def test_geojson_feature_collection_is_supported():
    document = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "r1",
                "properties": {"route_name": "R1", "stops": []},
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.2], [36.801, -1.2]]},
            }
        ],
    }
    report = analyse_route_network(document)
    assert report["summary"]["route_count"] == 1
    assert report["routes"][0]["route_id"] == "r1"


def test_duplicate_route_ids_are_rejected():
    routes = [
        _route("same", "A", [[36.8, -1.2], [36.801, -1.2]], []),
        _route("same", "B", [[36.8, -1.201], [36.801, -1.201]], []),
    ]
    try:
        analyse_route_network({"routes": routes})
    except ValueError as error:
        assert "unique" in str(error)
    else:
        raise AssertionError("duplicate route IDs must be rejected")


def test_out_of_range_coordinates_are_rejected():
    routes = [_route("bad", "Bad", [[190, -1.2], [191, -1.2]], [])]
    try:
        analyse_route_network({"routes": routes})
    except ValueError as error:
        assert "WGS84" in str(error)
    else:
        raise AssertionError("out-of-range coordinates must be rejected")
