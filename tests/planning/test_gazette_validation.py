from tessellatum_foundry.planning.gazette_graph import _make_graph
from tessellatum_foundry.planning.gazette_validation import (
    build_required_place_anchor_sequence,
    validate_gazette_candidate,
    validate_gazette_route_graph,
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


def _candidate_from_derived_path(roads, edge_ids, *, anchor_input=None):
    _, by_feature, _, _, _, _, _ = _make_graph(roads, anchor_input or {})
    edges = {
        edge["edge_id"]: edge
        for feature_edges in by_feature.values()
        for edge in feature_edges
    }
    path = [edges[edge_id] for edge_id in edge_ids]
    coordinates = list(path[0]["coordinates"])
    for edge in path[1:]:
        coordinates.extend(edge["coordinates"][1:])
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coordinates},
            "properties": {
                "derived_edge_ids": edge_ids,
                "source_feature_ids": list(dict.fromkeys(edge["source_feature_id"] for edge in path)),
            },
        }],
    }


def test_independent_graph_validation_accepts_exact_directed_edge_path_and_anchors():
    roads = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature", "id": "road-a",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.82, -1.3]]},
            "properties": {"name": "Alpha Road", "oneway": "yes", "access": "yes", "bus": "yes"},
        }],
    }
    anchors = {
        "origin": {"coordinates": [36.8, -1.3], "max_snap_distance_m": 10},
        "destination": {"coordinates": [36.82, -1.3], "max_snap_distance_m": 10},
        "instruction:outbound:1": {"coordinates": [36.81, -1.3], "max_snap_distance_m": 10},
    }
    _, by_feature, _, _, _, _, _ = _make_graph(roads, anchors)
    edge_ids = [edge["edge_id"] for edge in by_feature["road-a"] if edge["edge_id"].endswith(":0:0") or edge["edge_id"].endswith(":1:0")]
    candidate = _candidate_from_derived_path(roads, edge_ids, anchor_input=anchors)

    result = validate_gazette_route_graph(candidate, roads, [], anchor_input=anchors, direction="outbound")

    assert result["passed"] is True
    assert result["checks"]["directed_edges_available"] is True
    assert result["checks"]["terminal_anchor_nodes_match"] is True
    assert result["checks"]["intermediate_anchor_nodes_visited_in_order"] is True
    assert result["checks"]["candidate_geometry_matches_derived_edges"] is True


def test_independent_graph_validation_detects_prohibited_turn_transition():
    roads = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature", "id": "road-a",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Alpha Road"},
            },
            {
                "type": "Feature", "id": "road-b",
                "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                "properties": {"name": "Beta Road"},
            },
        ],
    }
    _, by_feature, _, _, _, _, _ = _make_graph(roads)
    candidate = _candidate_from_derived_path(
        roads, [by_feature["road-a"][0]["edge_id"], by_feature["road-b"][0]["edge_id"]]
    )
    restrictions = [{
        "id": 55, "source_id": "relation/55",
        "from_feature_id": "road-a", "to_feature_id": "road-b",
        "via_coordinates": [36.81, -1.3], "restriction": "no_straight_on", "except": [],
    }]

    result = validate_gazette_route_graph(candidate, roads, restrictions)

    assert result["passed"] is False
    assert result["checks"]["turn_restrictions_respected"] is False
    assert result["issues"][0]["code"] == "candidate_violates_sourced_turn_restriction"


def test_independent_graph_validation_detects_reverse_traversal_of_oneway_road():
    roads = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature", "id": "road-a",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.82, -1.3]]},
            "properties": {"name": "Alpha Road", "oneway": "yes"},
        }],
    }
    candidate = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[36.82, -1.3], [36.8, -1.3]]},
            "properties": {"derived_edge_ids": ["road-a:0:0:reverse"], "source_feature_ids": ["road-a"]},
        }],
    }

    result = validate_gazette_route_graph(candidate, roads, [])

    assert result["passed"] is False
    assert result["checks"]["directed_edges_available"] is False
    assert result["issues"][0]["code"] == "candidate_edge_direction_not_available"


def test_independent_graph_validation_detects_bus_restricted_road_edge():
    roads = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature", "id": "road-a",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.82, -1.3]]},
            "properties": {"name": "Alpha Road", "access": "no"},
        }],
    }
    _, by_feature, _, _, _, _, _ = _make_graph(roads)
    edge_id = by_feature["road-a"][0]["edge_id"]
    candidate = _candidate_from_derived_path(roads, [edge_id])

    result = validate_gazette_route_graph(candidate, roads, [])

    assert result["passed"] is False
    assert result["checks"]["bus_access_allowed"] is False
    assert any(issue["code"] == "candidate_edge_restricted_for_bus_access" for issue in result["issues"])


def test_independent_graph_validation_rejects_reversed_geometry_with_forward_edge_ids():
    roads = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature", "id": "road-a",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.82, -1.3]]},
            "properties": {"name": "Alpha Road", "oneway": "yes"},
        }],
    }
    _, by_feature, _, _, _, _, _ = _make_graph(roads)
    edge_id = by_feature["road-a"][0]["edge_id"]
    candidate = _candidate_from_derived_path(roads, [edge_id])
    candidate["features"][0]["geometry"]["coordinates"].reverse()

    result = validate_gazette_route_graph(candidate, roads, [])

    assert result["passed"] is False
    assert result["checks"]["candidate_geometry_matches_derived_edges"] is False
