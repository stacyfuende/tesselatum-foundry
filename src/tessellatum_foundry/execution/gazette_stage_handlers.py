"""Concrete deterministic handlers for early Gazette workflow stages.

These handlers deliberately stop at review gates. They do not acquire external
sources, infer missing instructions, connect route geometry, or approve routes.
"""
from __future__ import annotations

import json
import math
from typing import Any

from tessellatum_foundry.api.worker_identity import WorkerJobScope
from tessellatum_foundry.planning.gazette_route import GazetteRouteError, parse_gazette_route
from tessellatum_foundry.planning.place_review import (
    build_place_review_queue,
    place_review_readiness,
)


class GazetteStageInputError(ValueError):
    """A Gazette stage input or immutable source Artifact is invalid."""


def _json_bytes(value: dict[str, Any]) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _artifact_reference(record: dict[str, Any]) -> dict[str, str]:
    checksum = record.get("checksum")
    if not isinstance(checksum, dict):
        raise GazetteStageInputError("Artifact checksum is missing.")
    reference = {
        "artifact_id": record.get("artifact_id"),
        "version": record.get("version"),
        "checksum": checksum.get("value"),
    }
    if any(not isinstance(value, str) or not value.strip() for value in reference.values()):
        raise GazetteStageInputError("Artifact reference is incomplete.")
    return reference


def _read_verified_artifact(foundry: Any, reference: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
    if not isinstance(reference, dict) or not all(
        isinstance(reference.get(key), str) and reference[key].strip()
        for key in ("artifact_id", "version", "checksum")
    ):
        raise GazetteStageInputError("An exact immutable Artifact reference is required.")
    record = foundry.get_artifact(reference["artifact_id"], reference["version"])
    canonical = _artifact_reference(record)
    if canonical != {key: reference[key] for key in ("artifact_id", "version", "checksum")}:
        raise GazetteStageInputError("Artifact reference does not match its canonical checksum.")
    return record, foundry.read_artifact(record)


def _store_json_artifact(
    *,
    foundry: Any,
    scope: WorkerJobScope,
    artifact_id: str,
    document: dict[str, Any],
    role: str,
    parent_refs: list[dict[str, str]],
    rights: dict[str, Any] | None = None,
    extra_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record = foundry.store_artifact(
        artifact_id=artifact_id,
        version="1.0.0",
        content=_json_bytes(document),
        created_by=scope.worker_id,
        media_type="application/json",
        format_name="foundry-gazette-workflow-json",
        rights=rights,
        metadata={
            "artifact_role": role,
            "job_id": scope.job_id,
            "route_id": document.get("route_id"),
            "direction": document.get("direction"),
            "parent_artifacts": parent_refs,
            **(extra_metadata or {}),
        },
    )
    return _artifact_reference(record)


def _validate_parsed_route(
    parsed: dict[str, Any], route_id: str, direction: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(parsed, dict) or not isinstance(parsed.get("route"), dict):
        raise GazetteStageInputError("Server-parsed Gazette route is invalid.")
    if parsed["route"].get("route_id") != route_id:
        raise GazetteStageInputError("Parsed Gazette route ID does not match the Job.")
    if direction not in {"outbound", "return"}:
        raise GazetteStageInputError("Direction must be outbound or return.")
    directions = parsed.get("directions")
    if not isinstance(directions, list):
        raise GazetteStageInputError("Parsed Gazette route directions must be a list.")
    matches = [
        item for item in directions
        if isinstance(item, dict) and item.get("direction") == direction
    ]
    if len(matches) != 1 or not isinstance(matches[0].get("instructions"), list):
        raise GazetteStageInputError("Exactly one complete direction is required.")
    scoped = {
        **{key: value for key, value in parsed.items() if key != "directions"},
        "directions": matches,
    }
    return scoped, matches[0]


def _validate_route_request(request: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if "parsed_route" in request:
        raise GazetteStageInputError(
            "parsed_route is server-generated; submit the Gazette source and original direction text."
        )
    required = {"source", "route", "outbound_text"}
    if required - set(request):
        raise GazetteStageInputError(
            "Job requires source, route, outbound_text and the selected direction."
        )
    try:
        parsed = parse_gazette_route(
            source=request["source"],
            route=request["route"],
            outbound_text=request["outbound_text"],
            return_text=request.get("return_text"),
        )
    except GazetteRouteError as error:
        raise GazetteStageInputError(str(error)) from error
    return _validate_parsed_route(parsed, request.get("route_id"), request.get("direction"))


def validate_gazette_route_job_request(
    request: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Pure source-first preflight; route stops are optional provider discoveries.

    Existing user-supplied stop collections remain supported for backward
    compatibility, but a Gazette Job can now start from its source and route
    instructions alone. The place-acquisition stage creates provisional
    WGS84 candidates before network routing.
    """
    if not isinstance(request, dict):
        raise GazetteStageInputError("Gazette Job request must be an object.")
    parsed, direction = _validate_route_request(request)
    stops = request.get("stops")
    if stops is None:
        return parsed, direction
    features = stops.get("features") if isinstance(stops, dict) else None
    if (
        not isinstance(stops, dict) or stops.get("type") != "FeatureCollection"
        or not isinstance(features, list) or not 2 <= len(features) <= 50
    ):
        raise GazetteStageInputError(
            "Optional stops must be a Point FeatureCollection with 2–50 ordered stops."
        )
    stop_ids = []
    for index, feature in enumerate(features):
        geometry = feature.get("geometry") if isinstance(feature, dict) else None
        coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None
        stop_id = feature.get("id") if isinstance(feature, dict) else None
        if (
            not isinstance(stop_id, str) or not stop_id.strip()
            or not isinstance(geometry, dict) or geometry.get("type") != "Point"
            or not isinstance(coordinates, (list, tuple)) or len(coordinates) != 2
            or any(
                isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)
                for value in coordinates
            )
            or not -180 <= coordinates[0] <= 180
            or not -90 <= coordinates[1] <= 90
        ):
            raise GazetteStageInputError(
                f"Optional stop {index} must have a stable ID and a finite 2D WGS84 Point."
            )
        stop_ids.append(stop_id)
    if len(set(stop_ids)) != len(stop_ids):
        raise GazetteStageInputError("Stop identifiers must be unique.")
    return parsed, direction


def create_gazette_core_stage_handlers() -> dict[str, Any]:
    """Return concrete route-input, road-review and place-review handlers.

    Source acquisition, graph reconstruction and validation remain separate
    injected stages because they require provider/graph adapters and exact
    source lineage. This factory supplies no live network transport.
    """
    def route_candidate(*, foundry: Any, scope: WorkerJobScope, artifacts: Any,
                        request: dict[str, Any], checkpoint: dict[str, Any]) -> dict[str, Any]:
        parsed, direction = validate_gazette_route_job_request(request)
        stops = request.get("stops")
        route_document = {
            "route_id": request["route_id"],
            "direction": request["direction"],
            "parsed_route": parsed,
            "source_instruction_count": len(direction["instructions"]),
            "route_approval_status": "not_approved",
        }
        parsed_ref = _store_json_artifact(
            foundry=foundry,
            scope=scope,
            artifact_id=f"gazette-job-{scope.job_id}-parsed-{getattr(scope, 'stage', 'route_candidate')}",
            document=route_document,
            role="gazette_parsed_route_direction",
            parent_refs=[],
            rights=None,
        )
        stops_ref = None
        if stops is not None:
            stops_record = foundry.store_artifact(
                artifact_id=f"gazette-job-{scope.job_id}-stops",
                version="1.0.0",
                content=_json_bytes(stops),
                created_by=scope.worker_id,
                media_type="application/vnd.tessellatum.spatial-feature-collection+json",
                format_name="Foundry Spatial Feature Collection JSON",
                spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                         "geometry_types": ["Point"]},
                metadata={
                    "artifact_role": "gazette_route_stops",
                    "job_id": scope.job_id,
                    "route_id": request["route_id"],
                    "direction": request["direction"],
                    "candidate_status": "user_supplied_unreviewed",
                },
            )
            stops_ref = _artifact_reference(stops_record)
        return {
            "outcome": "continue",
            "checkpoint_updates": {
                "parsed_route": parsed,
                "parsed_route_artifact": parsed_ref,
                **({"stops_artifact": stops_ref} if stops_ref else {}),
                "route_approval_status": "not_approved",
            },
            "artifact_refs": [
                {"artifact_id": parsed_ref["artifact_id"], "version": parsed_ref["version"]},
                *([{"artifact_id": stops_ref["artifact_id"], "version": stops_ref["version"]}] if stops_ref else []),
            ],
            "detail": {"stage": "source_route_parsed", "instruction_count": len(direction["instructions"]), "stop_source": "user_supplied" if stops_ref else "pending_place_discovery"},
        }

    def road_review(*, foundry: Any, scope: WorkerJobScope, artifacts: Any,
                    request: dict[str, Any], checkpoint: dict[str, Any]) -> dict[str, Any]:
        queue = checkpoint.get("road_review_queue")
        record, _ = _read_verified_artifact(foundry, queue)
        if record.get("metadata", {}).get("artifact_role") != "gazette_route_review_queue":
            raise GazetteStageInputError("Road review queue Artifact has an unexpected role.")
        return {
            "outcome": "waiting_for_review",
            "checkpoint_updates": {"road_review_queue": _artifact_reference(record)},
            "artifact_refs": [{"artifact_id": record["artifact_id"], "version": record["version"]}],
            "detail": {"review_gate": "road_instruction_selection"},
        }

    def place_review(*, foundry: Any, scope: WorkerJobScope, artifacts: Any,
                     request: dict[str, Any], checkpoint: dict[str, Any]) -> dict[str, Any]:
        parsed = checkpoint.get("parsed_route")
        parsed, _ = _validate_parsed_route(parsed, request.get("route_id"), request.get("direction"))
        gazetteer_record, gazetteer_bytes = _read_verified_artifact(
            foundry, checkpoint.get("gazetteer_artifact")
        )
        metadata = gazetteer_record.get("metadata", {})
        spatial = gazetteer_record.get("spatial", {})
        gazetteer_rights = gazetteer_record.get("rights") or {}
        if (
            metadata.get("artifact_role") != "place_gazetteer"
            or spatial.get("crs") != {"authority": "EPSG", "code": 4326}
            or not all(
                isinstance(gazetteer_rights.get(key), str) and gazetteer_rights[key].strip()
                for key in ("source_uri", "license_id", "attribution")
            )
        ):
            raise GazetteStageInputError(
                "Place review requires a WGS84 place_gazetteer Artifact with source URI, licence and attribution."
            )
        try:
            gazetteer = json.loads(gazetteer_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise GazetteStageInputError("Place gazetteer Artifact is not valid UTF-8 GeoJSON.") from error
        gazetteer_ref = _artifact_reference(gazetteer_record)
        queue = build_place_review_queue(
            parsed, gazetteer,
            gazetteer_artifact={
                **gazetteer_ref,
                "artifact_role": "place_gazetteer",
                "crs": {"authority": "EPSG", "code": 4326},
            },
        )
        queue["direction"] = request["direction"]
        queue_ref = _store_json_artifact(
            foundry=foundry,
            scope=scope,
            artifact_id=f"gazette-job-{scope.job_id}-place-review",
            document=queue,
            role="gazette_place_review_queue",
            parent_refs=[gazetteer_ref],
            rights=gazetteer_record.get("rights"),
            extra_metadata={"source_gazetteer_artifact": gazetteer_ref},
        )
        return {
            "outcome": "waiting_for_review",
            "checkpoint_updates": {"place_review_queue": queue_ref},
            "artifact_refs": [{"artifact_id": queue_ref["artifact_id"], "version": queue_ref["version"]}],
            "detail": {"readiness": place_review_readiness(queue)},
        }

    return {
        "route_candidate": route_candidate,
        "road_review": road_review,
        "place_review": place_review,
    }
