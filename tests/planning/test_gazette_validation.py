from tessellatum_foundry.planning.gazette_validation import validate_gazette_candidate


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
