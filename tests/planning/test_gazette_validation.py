from tessellatum_foundry.planning.gazette_validation import (
    build_required_place_anchor_sequence,
    validate_gazette_candidate,
)


def _roads():
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "road-a",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Alpha Road"},
            },
            {
                "type": "Feature",
                "id": "road-b",
                "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                "properties": {"name": "Beta Road"},
            },
        ],
    }


def _candidate(coordinates=None, source_ids=None):
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": coordinates or [[36.8, -1.3], [36.81, -1.3], [36.82, -1.3]],
            },
            "properties": {
                "source_feature_ids": source_ids or ["road-a", "road-b"],
            },
        }],
    }


def test_candidate_validation_passes_for_geometry_covered_by_cited_roads():
    result = validate_gazette_candidate(_candidate(), _roads())

    assert result["passed"] is True
    assert result["status"] == "passed_structural_source_checks"
    assert result["validated_feature_count"] == 1
    assert result["candidate_length_m"] > 0
    assert result["checks"]["geometry_covered_by_cited_sources"] is True
    assert "not route approval" in result["limitations"][-1]


def test_candidate_validation_fails_when_source_reference_is_missing():
    result = validate_gazette_candidate(_candidate(source_ids=["road-a", "missing-road"]), _roads())

    assert result["passed"] is False
    assert result["checks"]["source_feature_references_resolve"] is False
    assert result["issues"][0]["code"] == "source_feature_reference_not_found"


def test_candidate_validation_fails_when_geometry_leaves_cited_source_network():
    result = validate_gazette_candidate(
        _candidate(coordinates=[[36.8, -1.3], [36.81, -1.29], [36.82, -1.3]]),
        _roads(),
    )

    assert result["passed"] is False
    assert result["checks"]["geometry_covered_by_cited_sources"] is False
    assert any(
        issue["code"] == "candidate_geometry_exceeds_source_coverage_tolerance"
        for issue in result["issues"]
    )


def test_candidate_validation_rejects_invalid_tolerance():
    try:
        validate_gazette_candidate(_candidate(), _roads(), source_tolerance_m=0)
    except ValueError as error:
        assert "source_tolerance_m" in str(error)
    else:
        raise AssertionError("A zero source tolerance must be rejected.")


def _approved_place_anchors():
    return [
        {
            "source_id": "origin-point", "coordinates": [36.8, -1.3],
            "max_snap_distance_m": 10, "position": "route_start",
        },
        {
            "source_id": "gpo-point", "coordinates": [36.81, -1.3],
            "max_snap_distance_m": 10, "position": "intermediate", "sequence": 1,
        },
        {
            "source_id": "destination-point", "coordinates": [36.82, -1.3],
            "max_snap_distance_m": 10, "position": "route_end",
        },
    ]


def test_candidate_validation_checks_approved_place_anchors_and_route_order():
    result = validate_gazette_candidate(
        _candidate(), _roads(), required_place_anchors=_approved_place_anchors()
    )

    assert result["passed"] is True
    assert result["checks"]["approved_place_anchors_present"] is True
    assert result["checks"]["approved_place_anchor_order_preserved"] is True
    assert [item["position"] for item in result["place_anchor_checks"]] == [
        "route_start", "intermediate", "route_end",
    ]


def test_candidate_validation_fails_when_approved_place_anchor_is_not_on_route():
    anchors = _approved_place_anchors()
    anchors[1]["coordinates"] = [36.815, -1.29]
    result = validate_gazette_candidate(
        _candidate(), _roads(), required_place_anchors=anchors
    )

    assert result["passed"] is False
    assert result["checks"]["approved_place_anchors_present"] is False
    assert any(
        issue["code"] == "approved_place_anchor_not_on_candidate_geometry"
        for issue in result["issues"]
    )


def test_candidate_validation_fails_when_anchor_order_differs_from_gazette_sequence():
    anchors = _approved_place_anchors()
    anchors.insert(2, {
        "source_id": "market-point", "coordinates": [36.815, -1.3],
        "max_snap_distance_m": 10, "position": "intermediate", "sequence": 2,
    })
    anchors[1]["coordinates"] = [36.818, -1.3]
    anchors[1]["sequence"] = 1
    result = validate_gazette_candidate(
        _candidate(), _roads(), required_place_anchors=anchors
    )

    assert result["passed"] is False
    assert result["checks"]["approved_place_anchors_present"] is True
    assert result["checks"]["approved_place_anchor_order_preserved"] is False
    assert any(
        issue["code"] == "approved_place_anchor_order_not_preserved"
        for issue in result["issues"]
    )


def test_candidate_validation_rejects_malformed_required_place_anchor_records():
    try:
        validate_gazette_candidate(_candidate(), _roads(), required_place_anchors=[None])
    except ValueError as error:
        assert "must be an object" in str(error)
    else:
        raise AssertionError("Malformed required place anchors must be rejected.")


def test_required_place_anchor_sequence_reverses_terminals_but_not_return_instruction_order():
    constraints = {
        "approved_terminal_anchors": {
            "origin": {"source_id": "origin", "coordinates": [36.8, -1.3], "max_snap_distance_m": 10},
            "destination": {"source_id": "destination", "coordinates": [36.82, -1.3], "max_snap_distance_m": 10},
        },
        "approved_intermediate_anchors": [
            {"source_id": "later", "coordinates": [36.815, -1.3], "max_snap_distance_m": 10, "sequence": 5},
            {"source_id": "earlier", "coordinates": [36.81, -1.3], "max_snap_distance_m": 10, "sequence": 2},
        ],
    }

    outbound = build_required_place_anchor_sequence(constraints, "outbound")
    returning = build_required_place_anchor_sequence(constraints, "return")

    assert [item["source_id"] for item in outbound] == ["origin", "earlier", "later", "destination"]
    assert [item["source_id"] for item in returning] == ["destination", "earlier", "later", "origin"]


def test_required_place_anchor_sequence_rejects_duplicate_instruction_sequences():
    constraints = {
        "approved_terminal_anchors": {
            "origin": {"source_id": "origin"},
            "destination": {"source_id": "destination"},
        },
        "approved_intermediate_anchors": [
            {"source_id": "one", "sequence": 1},
            {"source_id": "two", "sequence": 1},
        ],
    }
    try:
        build_required_place_anchor_sequence(constraints, "outbound")
    except ValueError as error:
        assert "unique integer" in str(error)
    else:
        raise AssertionError("Duplicate Gazette instruction anchors must be rejected.")
