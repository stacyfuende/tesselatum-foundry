"""Independent structural and source-coverage validation for Gazette candidates.

This stage checks that candidate geometry is valid and traceable to the exact
road features cited by the reconstruction output. It does not certify legal
bus access, Gazette conformity, or operational service status.
"""
from __future__ import annotations

import math
from typing import Any

from pyproj import CRS, Transformer
from shapely.geometry import LineString, shape
from shapely.ops import transform, unary_union


class GazetteValidationError(ValueError):
    """Invalid candidate or source-network validation input."""


def validate_gazette_candidate(
    candidate: dict[str, Any],
    roads: dict[str, Any],
    *,
    source_tolerance_m: float = 2.0,
) -> dict[str, Any]:
    """Validate geometry integrity and traceability to cited source road features."""
    if not isinstance(source_tolerance_m, (int, float)) or isinstance(source_tolerance_m, bool):
        raise GazetteValidationError("source_tolerance_m must be a positive finite number.")
    if not math.isfinite(source_tolerance_m) or source_tolerance_m <= 0 or source_tolerance_m > 20:
        raise GazetteValidationError("source_tolerance_m must be greater than 0 and at most 20 metres.")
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
    issues: list[dict[str, Any]] = []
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

    passed = (
        bool(candidate["features"])
        and validated_features == len(candidate["features"])
        and all(checks[key] for key in (
            "geometry_valid",
            "coordinates_finite_and_wgs84",
            "source_feature_references_resolve",
            "geometry_covered_by_cited_sources",
        ))
    )
    return {
        "status": "passed_structural_source_checks" if passed else "failed_or_incomplete",
        "passed": passed,
        "checks": checks,
        "validated_feature_count": validated_features,
        "candidate_length_m": round(total_length_m, 2),
        "source_tolerance_m": source_tolerance,
        "issues": issues,
        "limitations": [
            "This validation checks geometry integrity and proximity to cited source-road geometries only.",
            "It does not independently certify turn legality, one-way compliance, bus access, Gazette transcription, or operational service.",
            "OSM coverage and tags are incomplete evidence; unknown remains unknown.",
            "A passing report is not route approval. Human review and authoritative operational checks remain required.",
        ],
    }
