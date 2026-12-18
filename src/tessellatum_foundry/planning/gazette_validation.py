"""Independent structural and source-coverage validation for Gazette candidates.

This stage checks that candidate geometry is valid and traceable to the exact
road features cited by the reconstruction output; independently rebuilds the
directed graph; verifies ordered edge references, continuity, geometry orientation,
one-way direction and bus-restricted edges; replays supported via-node turn
restrictions; and verifies approved place-anchor passage and order. It does not
establish complete restriction coverage, legal bus access, Gazette transcription
or operational service status.
"""
from __future__ import annotations

import math
from typing import Any

from pyproj import CRS, Transformer
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform, unary_union

from tessellatum_foundry.planning.gazette_graph import (
    GazetteGraphError,
    _make_graph,
    _turn_restriction_violations,
)


class GazetteValidationError(ValueError):
    """Invalid candidate or source-network validation input."""


def build_required_place_anchor_sequence(
    place_anchor_constraints: dict[str, Any], direction: str
) -> list[dict[str, Any]]:
    """Order immutable approved place anchors for one route direction."""
    if not isinstance(place_anchor_constraints, dict):
        raise GazetteValidationError("place_anchor_constraints must be an object.")
    if direction not in {"outbound", "return"}:
        raise GazetteValidationError("Candidate direction must be outbound or return.")
    terminals = place_anchor_constraints.get("approved_terminal_anchors")
    intermediates = place_anchor_constraints.get("approved_intermediate_anchors", [])
    if (
        not isinstance(terminals, dict)
        or not all(isinstance(terminals.get(role), dict) for role in ("origin", "destination"))
        or not isinstance(intermediates, list)
        or len(intermediates) > 100
        or any(not isinstance(anchor, dict) for anchor in intermediates)
    ):
        raise GazetteValidationError("Approved terminal or intermediate place-anchor lineage is incomplete.")
    seen_sequences = set()
    for anchor in intermediates:
        sequence = anchor.get("sequence")
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence in seen_sequences:
            raise GazetteValidationError("Approved intermediate place anchors need unique integer Gazette instruction sequences.")
        seen_sequences.add(sequence)
    start_role, end_role = (
        ("destination", "origin") if direction == "return"
        else ("origin", "destination")
    )
    return [
        {**terminals[start_role], "position": "route_start"},
        *[
            {**anchor, "position": "intermediate"}
            for anchor in sorted(intermediates, key=lambda item: item["sequence"])
        ],
        {**terminals[end_role], "position": "route_end"},
    ]


def build_place_anchor_graph_input(
    place_anchor_constraints: dict[str, Any], direction: str
) -> dict[str, dict[str, Any]]:
    """Build the exact graph snap inputs represented by an approved place review."""
    required = build_required_place_anchor_sequence(place_anchor_constraints, direction)
    terminals = place_anchor_constraints["approved_terminal_anchors"]
    graph_anchors = {
        role: {
            "coordinates": terminals[role]["coordinates"],
            "max_snap_distance_m": terminals[role]["max_snap_distance_m"],
        }
        for role in ("origin", "destination")
    }
    for anchor in required[1:-1]:
        graph_anchors[f"instruction:{direction}:{anchor['sequence']}"] = {
            "coordinates": anchor["coordinates"],
            "max_snap_distance_m": anchor["max_snap_distance_m"],
        }
    return graph_anchors


def validate_gazette_route_graph(
    candidate: dict[str, Any],
    roads: dict[str, Any],
    turn_restrictions: list[dict[str, Any]],
    *,
    anchor_input: dict[str, dict[str, Any]] | None = None,
    direction: str = "outbound",
) -> dict[str, Any]:
    """Independently verify the candidate's ordered directed-edge path."""
    if direction not in {"outbound", "return"}:
        raise GazetteValidationError("Graph validation direction must be outbound or return.")
    if not isinstance(turn_restrictions, list) or len(turn_restrictions) > 500:
        raise GazetteValidationError("turn_restrictions must be a list of at most 500 records.")
    if anchor_input is None:
        anchor_input = {}
    if not isinstance(anchor_input, dict):
        raise GazetteValidationError("anchor_input must be an object.")
    features = candidate.get("features") if isinstance(candidate, dict) else None
    if not isinstance(features, list) or len(features) != 1 or not isinstance(features[0], dict):
        return {
            "passed": False,
            "checks": {
                "derived_edge_references_resolve": False,
                "edge_sequence_is_contiguous": False,
                "directed_edges_available": False,
                "bus_access_allowed": False,
                "turn_restrictions_respected": False,
                "terminal_anchor_nodes_match": not bool(anchor_input),
                "intermediate_anchor_nodes_visited_in_order": not any(key.startswith("instruction:") for key in anchor_input),
                "candidate_geometry_matches_derived_edges": False,
            },
            "issues": [{"code": "graph_validation_requires_one_direction_feature"}],
            "review_requirements": [],
        }
    properties = features[0].get("properties")
    edge_ids = properties.get("derived_edge_ids") if isinstance(properties, dict) else None
    if not isinstance(edge_ids, list) or not edge_ids or len(edge_ids) > 20000 or any(not isinstance(value, str) or not value for value in edge_ids):
        return {
            "passed": False,
            "checks": {
                "derived_edge_references_resolve": False,
                "edge_sequence_is_contiguous": False,
                "directed_edges_available": False,
                "bus_access_allowed": False,
                "turn_restrictions_respected": False,
                "terminal_anchor_nodes_match": not bool(anchor_input),
                "intermediate_anchor_nodes_visited_in_order": not any(key.startswith("instruction:") for key in anchor_input),
                "candidate_geometry_matches_derived_edges": False,
            },
            "issues": [{"code": "candidate_missing_ordered_derived_edge_ids"}],
            "review_requirements": [],
        }

    try:
        adjacency, by_feature, _, _, anchor_nodes, anchor_diagnostics, _network_feature_ids = _make_graph(roads, anchor_input)
    except GazetteGraphError as error:
        raise GazetteValidationError(f"Source graph could not be rebuilt for independent validation: {error}") from error
    edge_by_id = {
        edge["edge_id"]: edge
        for feature_edges in by_feature.values()
        for edge in feature_edges
    }
    traversable_ids = {
        edge["edge_id"]
        for edges in adjacency.values()
        for edge in edges
    }
    issues: list[dict[str, Any]] = []
    path_edges = []
    edge_references_resolve = True
    directed_edges_available = True
    bus_access_allowed = True
    for edge_id in edge_ids:
        edge = edge_by_id.get(edge_id)
        if edge is None:
            edge_references_resolve = False
            reverse_id = edge_id[:-8] if edge_id.endswith(":reverse") else edge_id + ":reverse"
            issue_code = "candidate_edge_direction_not_available" if reverse_id in edge_by_id else "candidate_edge_not_found_in_source_graph"
            issues.append({"code": issue_code, "derived_edge_id": edge_id})
            directed_edges_available = False
            continue
        if edge_id not in traversable_ids:
            bus_access_allowed = False
            issues.append({
                "code": "candidate_edge_restricted_for_bus_access",
                "derived_edge_id": edge_id,
                "source_feature_id": edge["source_feature_id"],
            })
        path_edges.append(edge)

    edge_sequence_is_contiguous = len(path_edges) == len(edge_ids)
    if edge_sequence_is_contiguous:
        for index, (previous, following) in enumerate(zip(path_edges, path_edges[1:])):
            if previous["end"] != following["start"]:
                edge_sequence_is_contiguous = False
                issues.append({
                    "code": "candidate_derived_edge_sequence_disconnected",
                    "edge_index": index,
                    "previous_edge_id": previous["edge_id"],
                    "following_edge_id": following["edge_id"],
                })

    turn_violations = []
    if len(path_edges) == len(edge_ids):
        try:
            turn_violations = _turn_restriction_violations(path_edges, turn_restrictions, "bus")
        except GazetteGraphError as error:
            raise GazetteValidationError(f"Turn-restriction validation input is invalid: {error}") from error
    for violation in turn_violations:
        issues.append({"code": "candidate_violates_sourced_turn_restriction", **violation})
    turn_restrictions_respected = not turn_violations

    terminal_anchors_match = True
    terminal_anchors_evaluated = "origin" in anchor_input and "destination" in anchor_input
    if terminal_anchors_evaluated:
        start_role, end_role = (
            ("destination", "origin") if direction == "return"
            else ("origin", "destination")
        )
        start_node, end_node = anchor_nodes.get(start_role), anchor_nodes.get(end_role)
        terminal_anchors_match = (
            start_node is not None and end_node is not None and bool(path_edges)
            and path_edges[0]["start"] == start_node
            and path_edges[-1]["end"] == end_node
            and anchor_diagnostics.get(start_role, {}).get("status") == "snapped"
            and anchor_diagnostics.get(end_role, {}).get("status") == "snapped"
        )
        if not terminal_anchors_match:
            issues.append({"code": "candidate_path_does_not_connect_approved_terminal_nodes"})

    intermediate_anchor_nodes_match = True
    intermediate_keys = sorted(
        (key for key in anchor_input if key.startswith(f"instruction:{direction}:")),
        key=lambda key: int(key.rsplit(":", 1)[1]),
    )
    previous_position = -1
    for key in intermediate_keys:
        node = anchor_nodes.get(key)
        diagnostic = anchor_diagnostics.get(key, {})
        position = None
        if node is not None and path_edges:
            for index, edge in enumerate(path_edges):
                if edge["end"] == node:
                    position = index + 1
                    break
                if edge["start"] == node:
                    position = index
                    break
        if (
            node is None or position is None or position < previous_position
            or diagnostic.get("status") != "snapped"
        ):
            intermediate_anchor_nodes_match = False
            issues.append({
                "code": "candidate_path_does_not_visit_approved_intermediate_anchor_in_order",
                "anchor_key": key,
                "snap_diagnostic": diagnostic,
            })
        if position is not None:
            previous_position = position

    geometry_matches_derived_edges = False
    candidate_geometry = features[0].get("geometry")
    try:
        candidate_line = shape(candidate_geometry) if isinstance(candidate_geometry, dict) else None
        if isinstance(candidate_line, LineString) and not candidate_line.is_empty and path_edges and edge_sequence_is_contiguous:
            edge_coordinates = list(path_edges[0]["coordinates"])
            for edge in path_edges[1:]:
                edge_coordinates.extend(edge["coordinates"][1:])
            derived_line = LineString(edge_coordinates)
            lon, lat = candidate_line.centroid.x, candidate_line.centroid.y
            local_crs = CRS.from_proj4(
                f"+proj=aeqd +lat_0={lat:.8f} +lon_0={lon:.8f} +datum=WGS84 +units=m +no_defs"
            )
            project = Transformer.from_crs("EPSG:4326", local_crs, always_xy=True).transform
            projected_candidate = transform(project, candidate_line)
            projected_derived = transform(project, derived_line)
            start_gap_m = Point(projected_candidate.coords[0]).distance(Point(projected_derived.coords[0]))
            end_gap_m = Point(projected_candidate.coords[-1]).distance(Point(projected_derived.coords[-1]))
            geometry_matches_derived_edges = (
                projected_candidate.hausdorff_distance(projected_derived) <= 2.0
                and abs(projected_candidate.length - projected_derived.length) <= 2.0
                and start_gap_m <= 2.0
                and end_gap_m <= 2.0
            )
    except Exception:
        geometry_matches_derived_edges = False
    if not geometry_matches_derived_edges:
        issues.append({"code": "candidate_geometry_does_not_match_ordered_derived_edges"})

    source_feature_ids = properties.get("source_feature_ids", []) if isinstance(properties, dict) else []
    derived_source_ids = list(dict.fromkeys(edge["source_feature_id"] for edge in path_edges))
    source_feature_ids_match = source_feature_ids == derived_source_ids
    if not source_feature_ids_match:
        issues.append({"code": "candidate_source_feature_sequence_differs_from_derived_edges"})

    direction_metadata_verified = all(edge.get("direction_verified") is True for edge in path_edges)
    bus_access_metadata_complete = all(edge.get("bus_access_status") != "unknown" for edge in path_edges)
    review_requirements = []
    if not direction_metadata_verified:
        review_requirements.append("One or more source roads lack explicit one-way/direction metadata; verify direction independently.")
    if not bus_access_metadata_complete:
        review_requirements.append("One or more source roads lack explicit bus-access evidence; legal bus access remains unverified.")
    checks = {
        "derived_edge_references_resolve": edge_references_resolve,
        "edge_sequence_is_contiguous": edge_sequence_is_contiguous,
        "directed_edges_available": directed_edges_available,
        "bus_access_allowed": bus_access_allowed,
        "turn_restrictions_respected": turn_restrictions_respected,
        "terminal_anchor_nodes_match": terminal_anchors_match,
        "intermediate_anchor_nodes_visited_in_order": intermediate_anchor_nodes_match,
        "candidate_geometry_matches_derived_edges": geometry_matches_derived_edges,
        "source_feature_sequence_matches": source_feature_ids_match,
        "direction_metadata_verified": direction_metadata_verified,
        "bus_access_metadata_complete": bus_access_metadata_complete,
    }
    passed = all(checks[key] for key in (
        "derived_edge_references_resolve", "edge_sequence_is_contiguous",
        "directed_edges_available", "bus_access_allowed", "turn_restrictions_respected",
        "terminal_anchor_nodes_match", "intermediate_anchor_nodes_visited_in_order",
        "candidate_geometry_matches_derived_edges", "source_feature_sequence_matches",
    ))
    return {
        "passed": passed,
        "checks": checks,
        "issues": issues,
        "review_requirements": review_requirements,
        "derived_edge_count": len(edge_ids),
        "source_feature_ids": derived_source_ids,
        "turn_restriction_violation_count": len(turn_violations),
        "anchor_constraints_evaluated": bool(anchor_input),
    }


def validate_gazette_candidate(
    candidate: dict[str, Any],
    roads: dict[str, Any],
    *,
    source_tolerance_m: float = 2.0,
    required_place_anchors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate source coverage and, when supplied, approved place-anchor passage/order."""
    if not isinstance(source_tolerance_m, (int, float)) or isinstance(source_tolerance_m, bool):
        raise GazetteValidationError("source_tolerance_m must be a positive finite number.")
    if not math.isfinite(source_tolerance_m) or source_tolerance_m <= 0 or source_tolerance_m > 20:
        raise GazetteValidationError("source_tolerance_m must be greater than 0 and at most 20 metres.")
    if required_place_anchors is not None:
        if not isinstance(required_place_anchors, list) or len(required_place_anchors) > 102:
            raise GazetteValidationError("required_place_anchors must be a list of at most 102 records.")
        if any(not isinstance(item, dict) for item in required_place_anchors):
            raise GazetteValidationError("Every required place anchor must be an object.")
        if required_place_anchors:
            if (
                required_place_anchors[0].get("position") != "route_start"
                or required_place_anchors[-1].get("position") != "route_end"
                or sum(item.get("position") == "route_start" for item in required_place_anchors) != 1
                or sum(item.get("position") == "route_end" for item in required_place_anchors) != 1
            ):
                raise GazetteValidationError("Place anchor sequence must begin with one route_start and end with one route_end.")
        previous_sequence = None
        for index, anchor in enumerate(required_place_anchors):
            if not isinstance(anchor, dict):
                raise GazetteValidationError(f"Required place anchor {index} must be an object.")
            if anchor.get("position") not in {"route_start", "intermediate", "route_end"}:
                raise GazetteValidationError(f"Required place anchor {index} has an unsupported position.")
            if not isinstance(anchor.get("source_id"), str) or not anchor["source_id"].strip():
                raise GazetteValidationError(f"Required place anchor {index} needs a source_id.")
            coordinates = anchor.get("coordinates")
            if (
                not isinstance(coordinates, list) or len(coordinates) != 2
                or any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in coordinates)
                or not (-180 <= coordinates[0] <= 180 and -90 <= coordinates[1] <= 90)
            ):
                raise GazetteValidationError(f"Required place anchor {index} needs finite WGS84 longitude/latitude coordinates.")
            tolerance = anchor.get("max_snap_distance_m")
            if (
                isinstance(tolerance, bool) or not isinstance(tolerance, (int, float))
                or not math.isfinite(tolerance) or not 0 < tolerance <= 1000
            ):
                raise GazetteValidationError(f"Required place anchor {index} needs a snap tolerance greater than 0 and at most 1000 metres.")
            if anchor["position"] == "intermediate":
                sequence = anchor.get("sequence")
                if isinstance(sequence, bool) or not isinstance(sequence, int):
                    raise GazetteValidationError(f"Intermediate place anchor {index} needs an integer Gazette instruction sequence.")
                if previous_sequence is not None and sequence <= previous_sequence:
                    raise GazetteValidationError("Intermediate place anchors must be supplied in strictly increasing Gazette instruction order.")
                previous_sequence = sequence

    for label, collection in (("candidate", candidate), ("roads", roads)):
        if not isinstance(collection, dict) or collection.get("type") != "FeatureCollection":
            raise GazetteValidationError(f"{label} must be a GeoJSON FeatureCollection.")
        if not isinstance(collection.get("features"), list):
            raise GazetteValidationError(f"{label}.features must be a list.")

    road_features: dict[str, dict[str, Any]] = {}
    for position, feature in enumerate(roads["features"]):
        if not isinstance(feature, dict):
            raise GazetteValidationError(f"roads feature {position} must be an object.")
        raw_id = feature.get("id", (feature.get("properties") or {}).get("osm_id"))
        if raw_id is None:
            continue
        road_features[str(raw_id)] = feature

    checks = {
        "candidate_feature_count": len(candidate["features"]),
        "geometry_valid": True,
        "coordinates_finite_and_wgs84": True,
        "source_feature_references_resolve": True,
        "geometry_covered_by_cited_sources": True,
    }
    if required_place_anchors is not None:
        checks["approved_place_anchors_present"] = True
        checks["approved_place_anchor_order_preserved"] = True
    issues: list[dict[str, Any]] = []
    place_anchor_checks: list[dict[str, Any]] = []
    validated_features = 0
    total_length_m = 0.0
    source_tolerance = float(source_tolerance_m)

    for position, feature in enumerate(candidate["features"]):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            issues.append({"code": "invalid_feature", "feature_index": position})
            checks["geometry_valid"] = False
            continue
        geometry_data = feature.get("geometry")
        try:
            geometry = shape(geometry_data) if isinstance(geometry_data, dict) else None
        except Exception:
            geometry = None
        if not isinstance(geometry, LineString) or geometry.is_empty or len(geometry.coords) < 2:
            issues.append({"code": "candidate_not_nonempty_linestring", "feature_index": position})
            checks["geometry_valid"] = False
            continue
        if not geometry.is_valid or not all(
            math.isfinite(value) and (-180 <= coord[0] <= 180) and (-90 <= coord[1] <= 90)
            for coord in geometry.coords for value in coord[:2]
        ):
            issues.append({"code": "invalid_or_non_wgs84_geometry", "feature_index": position})
            checks["geometry_valid"] = False
            checks["coordinates_finite_and_wgs84"] = False
            continue
        properties = feature.get("properties") or {}
        source_ids = properties.get("source_feature_ids")
        if not isinstance(source_ids, list) or not source_ids:
            issues.append({"code": "missing_source_feature_ids", "feature_index": position})
            checks["source_feature_references_resolve"] = False
            continue
        missing = [str(value) for value in source_ids if str(value) not in road_features]
        if missing:
            issues.append({
                "code": "source_feature_reference_not_found",
                "feature_index": position,
                "missing_source_feature_ids": missing,
            })
            checks["source_feature_references_resolve"] = False
            continue
        source_geometries = []
        for source_id in dict.fromkeys(str(value) for value in source_ids):
            source_geometry_data = road_features[source_id].get("geometry")
            try:
                source_geometry = shape(source_geometry_data) if isinstance(source_geometry_data, dict) else None
            except Exception:
                source_geometry = None
            if source_geometry is not None and not source_geometry.is_empty:
                source_geometries.append(source_geometry)
        if not source_geometries:
            issues.append({"code": "cited_sources_have_no_geometry", "feature_index": position})
            checks["source_feature_references_resolve"] = False
            continue

        lon, lat = geometry.centroid.x, geometry.centroid.y
        local_crs = CRS.from_proj4(
            f"+proj=aeqd +lat_0={lat:.8f} +lon_0={lon:.8f} +datum=WGS84 +units=m +no_defs"
        )
        project = Transformer.from_crs("EPSG:4326", local_crs, always_xy=True).transform
        projected_candidate = transform(project, geometry)
        projected_sources = [transform(project, item) for item in source_geometries]
        source_union = unary_union(projected_sources)
        uncovered = projected_candidate.difference(source_union.buffer(source_tolerance)).length
        uncovered_ratio = uncovered / max(projected_candidate.length, 1e-9)
        if uncovered_ratio > 0.01:
            checks["geometry_covered_by_cited_sources"] = False
            issues.append({
                "code": "candidate_geometry_exceeds_source_coverage_tolerance",
                "feature_index": position,
                "uncovered_length_m": round(uncovered, 3),
                "uncovered_length_ratio": round(uncovered_ratio, 6),
                "tolerance_m": source_tolerance,
            })
        total_length_m += projected_candidate.length
        validated_features += 1

    if required_place_anchors is not None:
        if len(candidate["features"]) != 1:
            checks["approved_place_anchors_present"] = False
            checks["approved_place_anchor_order_preserved"] = False
            issues.append({
                "code": "place_anchor_validation_requires_one_direction_geometry",
                "candidate_feature_count": len(candidate["features"]),
            })
        else:
            feature = candidate["features"][0]
            geometry_data = feature.get("geometry") if isinstance(feature, dict) else None
            try:
                anchor_geometry = shape(geometry_data) if isinstance(geometry_data, dict) else None
            except Exception:
                anchor_geometry = None
            if not isinstance(anchor_geometry, LineString) or anchor_geometry.is_empty or not anchor_geometry.is_valid:
                checks["approved_place_anchors_present"] = False
                checks["approved_place_anchor_order_preserved"] = False
                issues.append({"code": "place_anchor_validation_candidate_geometry_invalid"})
            else:
                lon, lat = anchor_geometry.centroid.x, anchor_geometry.centroid.y
                local_crs = CRS.from_proj4(
                    f"+proj=aeqd +lat_0={lat:.8f} +lon_0={lon:.8f} +datum=WGS84 +units=m +no_defs"
                )
                project = Transformer.from_crs("EPSG:4326", local_crs, always_xy=True).transform
                projected_line = transform(project, anchor_geometry)
                previous_measure = None
                for anchor in required_place_anchors:
                    point = transform(project, shape({
                        "type": "Point", "coordinates": anchor["coordinates"]
                    }))
                    distance_m = float(projected_line.distance(point))
                    measure_m = float(projected_line.project(point))
                    tolerance = float(anchor["max_snap_distance_m"])
                    present = distance_m <= tolerance
                    if not present:
                        checks["approved_place_anchors_present"] = False
                        issues.append({
                            "code": "approved_place_anchor_not_on_candidate_geometry",
                            "source_id": anchor["source_id"],
                            "position": anchor["position"],
                            "distance_to_candidate_m": round(distance_m, 3),
                            "max_snap_distance_m": tolerance,
                        })
                    endpoint_ok = True
                    if anchor["position"] == "route_start":
                        endpoint_ok = measure_m <= tolerance
                    elif anchor["position"] == "route_end":
                        endpoint_ok = projected_line.length - measure_m <= tolerance
                    if not endpoint_ok:
                        checks["approved_place_anchors_present"] = False
                        issues.append({
                            "code": "candidate_endpoint_not_at_approved_place_anchor",
                            "source_id": anchor["source_id"],
                            "position": anchor["position"],
                            "along_route_distance_m": round(measure_m, 3),
                            "candidate_length_m": round(projected_line.length, 3),
                            "max_snap_distance_m": tolerance,
                        })
                    order_ok = previous_measure is None or measure_m >= previous_measure - 0.01
                    if not order_ok:
                        checks["approved_place_anchor_order_preserved"] = False
                        issues.append({
                            "code": "approved_place_anchor_order_not_preserved",
                            "source_id": anchor["source_id"],
                            "position": anchor["position"],
                            "along_route_distance_m": round(measure_m, 3),
                            "previous_anchor_along_route_distance_m": round(previous_measure, 3),
                        })
                    place_anchor_checks.append({
                        "source_id": anchor["source_id"],
                        "position": anchor["position"],
                        "instruction_sequence": anchor.get("sequence"),
                        "distance_to_candidate_m": round(distance_m, 3),
                        "along_route_distance_m": round(measure_m, 3),
                        "max_snap_distance_m": tolerance,
                        "present": present and endpoint_ok,
                        "order_preserved": order_ok,
                    })
                    previous_measure = measure_m

    passed = (
        bool(candidate["features"])
        and validated_features == len(candidate["features"])
        and all(checks[key] for key in (
            "geometry_valid",
            "coordinates_finite_and_wgs84",
            "source_feature_references_resolve",
            "geometry_covered_by_cited_sources",
        ))
        and (
            required_place_anchors is None
            or all(checks[key] for key in (
                "approved_place_anchors_present",
                "approved_place_anchor_order_preserved",
            ))
        )
    )
    return {
        "status": "passed_structural_source_checks" if passed else "failed_or_incomplete",
        "passed": passed,
        "checks": checks,
        "validated_feature_count": validated_features,
        "candidate_length_m": round(total_length_m, 2),
        "source_tolerance_m": source_tolerance,
        "issues": issues,
        "place_anchor_checks": place_anchor_checks,
        "limitations": [
            "This validation checks geometry integrity, cited-source coverage and any supplied approved place-anchor passage/order constraints.",
            "It does not independently certify turn legality, one-way compliance, bus access, Gazette transcription, or operational service.",
            "OSM coverage and tags are incomplete evidence; unknown remains unknown.",
            "A passing report is not route approval. Human review and authoritative operational checks remain required.",
        ],
    }
