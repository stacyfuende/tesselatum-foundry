"""Authenticated, bounded HTTP boundary for Foundry network.route.

This is a single-service-token API intended for a trusted application backend.
It is not a public multi-tenant API: deploy behind TLS, ingress rate limiting,
and network access controls. Provider credentials remain server-side.
"""

from __future__ import annotations

import hmac
import json
import math
import os
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from pyproj import CRS
from pyproj.exceptions import CRSError
from shapely.errors import GEOSException
from shapely.geometry import shape
from typing import Any
from urllib.parse import unquote, urlsplit

from tessellatum_foundry import LocalFoundry
from tessellatum_foundry.storage.artifacts import ArtifactIntegrityError
from tessellatum_foundry.execution.recipes import RecipeExecutionPreconditionError
from tessellatum_foundry.capabilities.network_route import OpenRouteServiceAdapter
from tessellatum_foundry.planning.network_design import (
    NetworkDesignError,
    design_candidate_corridors,
)
from tessellatum_foundry.planning.network_import import (
    NetworkImportError,
    prepare_stop_graph,
)
from tessellatum_foundry.planning.gazette_route import (
    GazetteRouteError,
    parse_gazette_route,
    resolve_road_names,
    resolve_place_references,
)
from tessellatum_foundry.planning.gazette_graph import (
    GazetteGraphError,
    reconstruct_gazette_route,
)
from tessellatum_foundry.planning.gazette_waypoint_graph import (
    reconstruct_waypoint_segments,
    reconstruct_instruction_waypoint_segments,
)
from tessellatum_foundry.sources.openstreetmap import (
    BoundingBox,
    OpenStreetMapAcquisitionError,
    acquire_current_roads,
    acquire_current_ways,
)
from tessellatum_foundry.sources.openstreetmap_archive import OpenStreetMapArtifactArchive
from tessellatum_foundry.sources.source_schematic import (
    SourceSchematicError,
    persist_source_schematic,
)
from tessellatum_foundry.sources.source_reconciliation import (
    SourceReconciliationError,
    persist_source_reconciliation,
)
from tessellatum_foundry.planning.gazette_validation import (
    GazetteValidationError,
    build_place_anchor_graph_input,
    build_required_place_anchor_sequence,
    validate_gazette_candidate,
    validate_gazette_route_graph,
)
from tessellatum_foundry.planning.place_review import (
    build_place_review_queue,
    record_place_candidate_decision,
    place_review_readiness,
)
from tessellatum_foundry.planning.route_review import (
    build_direction_review_queues,
    record_candidate_decision,
    route_review_readiness,
)
from tessellatum_foundry.planning.spatial_operations import (
    SpatialOperationPlanningError,
    plan_vector_buffer,
)

_ROUTE_MEDIA = "application/vnd.tessellatum.spatial-feature-collection+json"
_LEGS_MEDIA = "application/vnd.tessellatum.network-route-legs+json"
_WGS84 = {"authority": "EPSG", "code": 4326}
_MAX_BODY_BYTES = 2 * 1024 * 1024
_MAX_ARTIFACT_UPLOAD_BYTES = 20 * 1024 * 1024
_ALLOWED_PARAMETERS = {
    "travel_profile",
    "objective",
    "round_trip",
    "max_route_distance_m",
    "max_route_duration_s",
}


class _BoundedHTTPServer(ThreadingHTTPServer):
    """Bound concurrent API requests; excess connections receive a 503."""

    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address, handler, *, max_concurrency: int = 4):
        if (
            not isinstance(max_concurrency, int)
            or isinstance(max_concurrency, bool)
            or not 1 <= max_concurrency <= 64
        ):
            raise ValueError("max_concurrency must be an integer between 1 and 64.")
        self._slots = threading.BoundedSemaphore(max_concurrency)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Connection: close\r\n"
                    b"Retry-After: 2\r\n"
                    b"Content-Length: 0\r\n\r\n"
                )
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def _route_cell(stops_artifact: dict[str, Any], parameters: dict[str, Any]) -> dict[str, Any]:
    return {
        "cell_id": f"api-network-route-{uuid.uuid4().hex}",
        "version": "1.0.0",
        "capability": {"capability_id": "network.route", "version": "1.0.0"},
        "inputs": {
            "stops": {
                "source": "artifact",
                "artifact": {
                    "artifact_id": stops_artifact["artifact_id"],
                    "version": stops_artifact["version"],
                },
            }
        },
        "parameters": parameters,
        "output_contracts": {
            "route": {
                "data_kind": "vector",
                "media_types": [_ROUTE_MEDIA],
                "crs": _WGS84,
                "geometry_types": ["LineString", "MultiLineString"],
            },
            "legs": {"data_kind": "table", "media_types": [_LEGS_MEDIA]},
        },
    }


def _normalize_osm_turn_restrictions(
    relations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """API compatibility wrapper around the shared conservative normalizer."""
    from tessellatum_foundry.planning.osm_restrictions import (
        normalize_osm_turn_restrictions,
    )

    return normalize_osm_turn_restrictions(relations)

def create_server(
    *,
    data_dir: Path,
    api_token: str,
    provider_api_key: str,
    host: str = "127.0.0.1",
    port: int = 8080,
    max_concurrency: int = 4,
    network_route_worker: Any | None = None,
    vector_buffer_worker: Any | None = None,
    vector_reproject_worker: Any | None = None,
    osm_transport: Any | None = None,
    overpass_endpoint: str = "https://overpass-api.de/api/interpreter",
) -> ThreadingHTTPServer:
    """Create the application-facing route API with an injected provider adapter."""
    if not isinstance(api_token, str) or len(api_token) < 32:
        raise ValueError("FOUNDRY_API_TOKEN must contain at least 32 characters.")
    worker = network_route_worker or OpenRouteServiceAdapter(api_key=provider_api_key)
    foundry = LocalFoundry(Path(data_dir), worker=vector_buffer_worker, reproject_worker=vector_reproject_worker, network_route_worker=worker)
    osm_archive = OpenStreetMapArtifactArchive(foundry.artifacts)

    class Handler(BaseHTTPRequestHandler):
        server_version = "FoundryRouteAPI/1.0"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:
            # Avoid logging request headers, tokens, query data, or provider details.
            return

        def _json(self, status: int, payload: dict[str, Any]) -> None:
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(encoded)


        def _execute_buffer(self, request: dict[str, Any]) -> None:
            allowed = {"features", "input_artifact", "input_crs", "distance", "unit"}
            if set(request) - allowed or "distance" not in request:
                self._json(400, {"error": {"code": "invalid_request", "message": "Request requires distance and exactly one of features or input_artifact; input_crs is required for inline features and optional for a stored artifact."}})
                return
            has_features = "features" in request
            has_artifact = "input_artifact" in request
            if has_features == has_artifact:
                self._json(400, {"error": {"code": "invalid_request", "message": "Supply exactly one input: features or input_artifact."}})
                return
            try:
                media_type = "application/vnd.tessellatum.spatial-feature-collection+json"
                if has_artifact:
                    reference = request["input_artifact"]
                    if (
                        not isinstance(reference, dict)
                        or set(reference) != {"artifact_id", "version"}
                        or not all(isinstance(reference[key], str) and reference[key].strip() for key in ("artifact_id", "version"))
                    ):
                        raise SpatialOperationPlanningError("input_artifact must contain only a non-empty artifact_id and version.")
                    source_artifact = foundry.get_artifact(reference["artifact_id"], reference["version"])
                    if source_artifact.get("media_type") != media_type:
                        raise SpatialOperationPlanningError("Referenced artifact is not a Foundry spatial FeatureCollection.")
                    spatial = source_artifact.get("spatial")
                    if not isinstance(spatial, dict) or spatial.get("kind") != "vector" or not spatial.get("crs"):
                        raise SpatialOperationPlanningError("Referenced artifact has no declared vector CRS metadata.")
                    artifact_crs = spatial["crs"]
                    try:
                        if isinstance(artifact_crs, dict):
                            if (
                                isinstance(artifact_crs.get("authority"), str)
                                and isinstance(artifact_crs.get("code"), (str, int))
                                and not isinstance(artifact_crs.get("code"), bool)
                            ):
                                declared_crs = CRS.from_authority(
                                    artifact_crs["authority"], str(artifact_crs["code"])
                                )
                            elif isinstance(artifact_crs.get("wkt2"), str):
                                declared_crs = CRS.from_wkt(artifact_crs["wkt2"])
                            else:
                                raise ValueError("CRS metadata has neither authority/code nor WKT2.")
                        else:
                            declared_crs = CRS.from_user_input(artifact_crs)
                        supplied_crs = (
                            CRS.from_user_input(request["input_crs"])
                            if "input_crs" in request else declared_crs
                        )
                    except Exception as error:
                        raise SpatialOperationPlanningError(
                            "Referenced artifact CRS metadata is invalid or unresolvable."
                        ) from error
                    if not supplied_crs.equals(declared_crs):
                        raise SpatialOperationPlanningError(
                            "input_crs conflicts with the referenced artifact's immutable CRS metadata."
                        )
                    authority = declared_crs.to_authority(min_confidence=100)
                    input_crs = f"{authority[0]}:{authority[1]}" if authority else declared_crs
                    features = json.loads(foundry.read_artifact(source_artifact).decode("utf-8"))
                else:
                    if "input_crs" not in request:
                        self._json(400, {"error": {"code": "invalid_request", "message": "input_crs is required when features are supplied inline."}})
                        return
                    features = request["features"]
                    input_crs = request["input_crs"]
                    geometry_types = sorted({
                        feature["geometry"]["type"]
                        for feature in features.get("features", [])
                        if isinstance(feature, dict)
                        and isinstance(feature.get("geometry"), dict)
                        and isinstance(feature["geometry"].get("type"), str)
                    }) if isinstance(features, dict) else []
                    if not geometry_types:
                        raise SpatialOperationPlanningError("Input contains no supported geometries.")
                    source_artifact = None

                plan = plan_vector_buffer(features, input_crs=input_crs, distance=request["distance"], unit=request.get("unit", "metres"))
                if has_artifact:
                    geometry_types = sorted({
                        feature["geometry"]["type"]
                        for feature in features["features"]
                        if isinstance(feature, dict)
                        and isinstance(feature.get("geometry"), dict)
                        and isinstance(feature["geometry"].get("type"), str)
                    })
                    if not geometry_types:
                        raise SpatialOperationPlanningError("Referenced artifact contains no supported geometries.")
                source_crs = plan["input_crs"]
                measurement_crs = plan["measurement_crs"]
                if source_artifact is None:
                    source_artifact = foundry.store_artifact(
                        artifact_id=f"conversation.input.{uuid.uuid4().hex}",
                        version="1.0.0",
                        content=json.dumps(features, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"),
                        created_by="foundry-api-service",
                        media_type=media_type,
                        format_name="Foundry Spatial Feature Collection JSON",
                        spatial={"kind": "vector", "crs": source_crs, "geometry_types": geometry_types},
                        metadata={"ingest": "conversational_spatial_operation", "requested_operation": "vector.buffer"},
                    )
                nodes = []
                edges = []
                previous = None

                def add_cell(capability, parameters, output_crs, output_types, binding, label, constraints=None):
                    cell_id = f"conversation-{uuid.uuid4().hex}"
                    node_id = f"step-{len(nodes) + 1}"
                    output_port = capability["output_ports"][0]
                    cell = {
                        "cell_id": cell_id,
                        "version": "1.0.0",
                        "capability": {"capability_id": capability["capability_id"], "version": capability["version"]},
                        "inputs": {"features": binding},
                        "parameters": parameters,
                        "output_contracts": {"result": {
                            "data_kind": "vector",
                            "media_types": output_port.get("media_types") or [media_type],
                            "crs": output_crs,
                            "geometry_types": output_types,
                            "validation_requirements": capability.get("validation_requirements", []),
                        }},
                    }
                    if constraints:
                        cell["constraints"] = constraints
                    foundry.register_cell(cell, created_by="foundry-api-service")
                    nodes.append({"node_id": node_id, "cell": {"cell_id": cell_id, "version": "1.0.0"}, "label": label})
                    if previous is not None:
                        edges.append({"from": {"node_id": previous[0], "output_port": "result"}, "to": {"node_id": node_id, "input_port": "features"}})
                    return (node_id, cell_id)

                if plan["measurement_method"] == "automatic_single_zone_wgs84_utm":
                    reproject = foundry.capabilities.get("vector.reproject", "1.0.0")
                    binding = {"source": "artifact", "artifact": {"artifact_id": source_artifact["artifact_id"], "version": source_artifact["version"]}}
                    previous = add_cell(reproject, {"target_crs": measurement_crs}, measurement_crs, geometry_types, binding, "Reproject to local measurement CRS")
                buffer_capability = foundry.capabilities.get("vector.buffer", "1.0.0")
                buffer_step = next(step for step in plan["execution_steps"] if step["operation"] == "vector.buffer")
                buffer_binding = (
                    {"source": "cell_output", "cell_id": previous[1], "cell_version": "1.0.0", "output_port": "result"}
                    if previous else
                    {"source": "artifact", "artifact": {"artifact_id": source_artifact["artifact_id"], "version": "1.0.0"}}
                )
                previous = add_cell(
                    buffer_capability,
                    {**buffer_step["parameters"], **plan["defaults"]},
                    measurement_crs,
                    ["Polygon", "MultiPolygon"],
                    buffer_binding,
                    "Construct buffer",
                    {"measurement_crs": measurement_crs, "linear_unit": buffer_step["parameters"]["unit"], "required_geometry_validity": True},
                )
                if plan["measurement_method"] == "automatic_single_zone_wgs84_utm":
                    reproject = foundry.capabilities.get("vector.reproject", "1.0.0")
                    binding = {"source": "cell_output", "cell_id": previous[1], "cell_version": "1.0.0", "output_port": "result"}
                    previous = add_cell(reproject, {"target_crs": source_crs}, source_crs, ["Polygon", "MultiPolygon"], binding, "Return result to input CRS")
                recipe_id = f"conversation-buffer-{uuid.uuid4().hex}"
                recipe = {
                    "recipe_id": recipe_id,
                    "version": "1.0.0",
                    "title": "Conversational vector buffer",
                    "description": "Registered Foundry reprojection and buffer capabilities composed as an immutable Recipe.",
                    "nodes": nodes,
                    "edges": edges,
                    "declared_outputs": [{"name": "result", "node_id": previous[0], "output_port": "result"}],
                    "metadata": {"intent": "vector.buffer", "measurement_crs": measurement_crs, "requested_distance": plan["requested_distance"]},
                }
                foundry.register_recipe(recipe, created_by="foundry-api-service")
                execution = foundry.execute_recipe(recipe_id=recipe_id, version="1.0.0", actor_id="foundry-api-service")
                if execution.status != "succeeded":
                    self._json(502, {"status": "failed", "execution_id": execution.execution_id, "failed_node_id": execution.failed_node_id, "error": execution.error, "plan": plan, "runs": {node_id: result.run for node_id, result in execution.node_results.items()}})
                    return
                artifact = execution.outputs["result"]
                result = json.loads(foundry.read_artifact(artifact).decode("utf-8"))
                self._json(200, {
                    "status": "succeeded",
                    "execution_id": execution.execution_id,
                    "recipe": execution.recipe,
                    "plan": plan,
                    "result": result,
                    "artifact": artifact,
                    "input_artifact": {"artifact_id": source_artifact["artifact_id"], "version": source_artifact["version"]},
                    "runs": {node_id: item.run for node_id, item in execution.node_results.items()},
                    "validation_reports": {node_id: item.validation_report for node_id, item in execution.node_results.items()},
                })
            except FileNotFoundError:
                self._json(404, {"error": {"code": "input_artifact_not_found", "message": "The referenced input Artifact version does not exist."}})
            except (SpatialOperationPlanningError, RecipeExecutionPreconditionError, ValueError, TypeError, KeyError) as error:
                self._json(422, {"error": {"code": "spatial_operation_execution_rejected", "message": str(error)}})

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            report_prefix = "/v1/network/gazette/reports/"
            if path.startswith(report_prefix):
                supplied = self.headers.get("Authorization", "")
                if not hmac.compare_digest(supplied, f"Bearer {api_token}"):
                    self._json(401, {"error": {"code": "unauthorized", "message": "Valid service credentials are required."}})
                    return
                parts = path[len(report_prefix):].split("/")
                if len(parts) != 2 or not all(parts) or any(part in {".", ".."} for part in parts):
                    self._json(400, {"error": {"code": "invalid_report_reference", "message": "Use an exact report Artifact ID and version."}})
                    return
                artifact_id, version = (unquote(part) for part in parts)
                if (
                    len(artifact_id) > 255 or len(version) > 128
                    or any(ch in artifact_id + version for ch in "/\\\\")
                    or not all(all(ch.isalnum() or ch in "._:-+" for ch in part) for part in (artifact_id, version))
                ):
                    self._json(400, {"error": {"code": "invalid_report_reference", "message": "Report Artifact ID or version contains unsupported characters."}})
                    return
                try:
                    artifact = foundry.get_artifact(artifact_id, version)
                    if artifact.get("media_type") != "application/json" or artifact.get("metadata", {}).get("artifact_role") != "gazette_route_reconstruction_report":
                        self._json(404, {"error": {"code": "reconstruction_report_not_found", "message": "The requested Artifact is not a Gazette reconstruction report."}})
                        return
                    report = json.loads(foundry.read_artifact(artifact).decode("utf-8"))
                    self._json(200, {
                        "artifact": {
                            "artifact_id": artifact["artifact_id"],
                            "version": artifact["version"],
                            "checksum": artifact["checksum"]["value"],
                            "created_at": artifact["created_at"],
                        },
                        "report": report,
                        "route_approval_status": "not_approved",
                    })
                except FileNotFoundError:
                    self._json(404, {"error": {"code": "reconstruction_report_not_found", "message": "The requested report Artifact version does not exist."}})
                except ArtifactIntegrityError:
                    self._json(422, {"error": {"code": "report_integrity_check_failed", "message": "Stored report bytes failed integrity verification; retrieval was stopped."}})
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, KeyError):
                    self._json(422, {"error": {"code": "report_retrieval_failed", "message": "The stored report could not be decoded as valid JSON."}})
                return
            artifact_content_prefix = "/v1/spatial/artifacts/"
            if path.startswith(artifact_content_prefix) and path.endswith("/content"):
                supplied = self.headers.get("Authorization", "")
                if not hmac.compare_digest(supplied, f"Bearer {api_token}"):
                    self._json(401, {"error": {"code": "unauthorized", "message": "Valid service credentials are required."}})
                    return
                reference = path[len(artifact_content_prefix):-len("/content")]
                parts = reference.split("/")
                if len(parts) != 2 or not all(parts) or any(part in {".", ".."} for part in parts):
                    self._json(400, {"error": {"code": "invalid_artifact_reference", "message": "Use an exact artifact ID and version."}})
                    return
                artifact_id, version = (unquote(part) for part in parts)
                if (
                    len(artifact_id) > 255 or len(version) > 128
                    or any(ch in artifact_id + version for ch in "/\\\\")
                    or not all(all(ch.isalnum() or ch in "._:-+" for ch in part) for part in (artifact_id, version))
                ):
                    self._json(400, {"error": {"code": "invalid_artifact_reference", "message": "Artifact ID or version contains unsupported characters."}})
                    return
                try:
                    artifact = foundry.get_artifact(artifact_id, version)
                    media_type = artifact.get("media_type")
                    if media_type not in {"application/json", _ROUTE_MEDIA}:
                        self._json(415, {"error": {"code": "unsupported_artifact_type", "message": "Only JSON and Foundry spatial FeatureCollection Artifacts can be retrieved."}})
                        return
                    content = foundry.read_artifact(artifact)
                    self.send_response(200)
                    self.send_header("Content-Type", f"{media_type}; charset=utf-8")
                    self.send_header("Content-Length", str(len(content)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("X-Artifact-Id", artifact["artifact_id"])
                    self.send_header("X-Artifact-Version", artifact["version"])
                    self.send_header("X-Artifact-Checksum", artifact["checksum"]["value"])
                    self.end_headers()
                    self.wfile.write(content)
                except FileNotFoundError:
                    self._json(404, {"error": {"code": "artifact_not_found", "message": "The requested Artifact version does not exist."}})
                except ArtifactIntegrityError:
                    self._json(422, {"error": {"code": "artifact_integrity_check_failed", "message": "Stored Artifact bytes failed integrity verification; retrieval was stopped."}})
                return
            artifact_prefix = "/v1/spatial/artifacts/"
            if path.startswith(artifact_prefix) and path.endswith("/inspect"):
                supplied = self.headers.get("Authorization", "")
                if not hmac.compare_digest(supplied, f"Bearer {api_token}"):
                    self._json(401, {"error": {"code": "unauthorized", "message": "Valid service credentials are required."}})
                    return
                reference = path[len(artifact_prefix):-len("/inspect")]
                parts = reference.split("/")
                if len(parts) != 2 or not all(parts) or any(part in {".", ".."} for part in parts):
                    self._json(400, {"error": {"code": "invalid_artifact_reference", "message": "Use an exact artifact ID and version."}})
                    return
                # Decode each URL path segment only after splitting, so an
                # encoded slash cannot change the route structure.
                artifact_id, version = (unquote(part) for part in parts)
                if (
                    len(artifact_id) > 255
                    or len(version) > 128
                    or any(ch in artifact_id + version for ch in "/\\\\")
                    or not all(
                        all(ch.isalnum() or ch in "._:-+" for ch in part)
                        for part in (artifact_id, version)
                    )
                ):
                    self._json(400, {"error": {"code": "invalid_artifact_reference", "message": "Artifact ID or version contains unsupported characters."}})
                    return
                try:
                    artifact = foundry.get_artifact(artifact_id, version)
                    if artifact.get("media_type") != _ROUTE_MEDIA:
                        self._json(415, {"error": {"code": "unsupported_artifact_type", "message": "Only Foundry spatial FeatureCollection Artifacts can be inspected."}})
                        return
                    collection = json.loads(foundry.read_artifact(artifact).decode("utf-8"))
                    if not isinstance(collection, dict) or collection.get("type") != "FeatureCollection" or not isinstance(collection.get("features"), list):
                        raise ValueError("Artifact content is not a valid GeoJSON FeatureCollection.")
                    geometries = []
                    null_count = 0
                    empty_count = 0
                    invalid_count = 0
                    validity_reasons = {}
                    geometry_types = set()
                    property_fields = set()
                    bounds = None
                    for feature in collection["features"]:
                        if not isinstance(feature, dict):
                            raise ValueError("FeatureCollection contains a malformed feature.")
                        properties = feature.get("properties")
                        if isinstance(properties, dict):
                            property_fields.update(str(key) for key in properties)
                        geometry = feature.get("geometry")
                        if geometry is None:
                            null_count += 1
                            continue
                        if not isinstance(geometry, dict):
                            raise ValueError("Feature contains a malformed geometry.")
                        parsed = shape(geometry)
                        geometry_types.add(parsed.geom_type)
                        if parsed.is_empty:
                            empty_count += 1
                            continue
                        geometries.append(parsed)
                        if not parsed.is_valid:
                            invalid_count += 1
                            reason = "invalid_geometry"
                            validity_reasons[reason] = validity_reasons.get(reason, 0) + 1
                        current = parsed.bounds
                        if current:
                            bounds = current if bounds is None else (
                                min(bounds[0], current[0]), min(bounds[1], current[1]),
                                max(bounds[2], current[2]), max(bounds[3], current[3]),
                            )
                    spatial = artifact.get("spatial") or {}
                    self._json(200, {
                        "artifact": {
                            "artifact_id": artifact["artifact_id"],
                            "version": artifact["version"],
                            "media_type": artifact["media_type"],
                            "size_bytes": artifact["size_bytes"],
                            "checksum": artifact["checksum"],
                            "created_at": artifact["created_at"],
                        },
                        "vector": {
                            "crs": spatial.get("crs"),
                            "feature_count": len(collection["features"]),
                            "geometry_types": sorted(geometry_types),
                            "bounds": list(bounds) if bounds is not None else None,
                            "null_geometry_count": null_count,
                            "empty_geometry_count": empty_count,
                            "invalid_geometry_count": invalid_count,
                            "valid_geometry_count": len(geometries) - invalid_count,
                            "property_fields": sorted(property_fields),
                        },
                        "inspection": {"content_checksum_verified": True, "artifact_modified": False},
                    })
                except FileNotFoundError:
                    self._json(404, {"error": {"code": "artifact_not_found", "message": "The requested Artifact version does not exist."}})
                except ArtifactIntegrityError:
                    self._json(422, {"error": {"code": "artifact_integrity_check_failed", "message": "Stored Artifact bytes failed integrity verification; inspection was stopped."}})
                except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                    self._json(422, {"error": {"code": "artifact_inspection_failed", "message": "Artifact content could not be inspected as a valid spatial FeatureCollection."}})
                return
            execution_prefix = "/v1/spatial/operations/executions/"
            if path.startswith(execution_prefix):
                supplied = self.headers.get("Authorization", "")
                if not hmac.compare_digest(supplied, f"Bearer {api_token}"):
                    self._json(401, {"error": {"code": "unauthorized", "message": "Valid service credentials are required."}})
                    return
                execution_id = path[len(execution_prefix):]
                if not execution_id.startswith("recipe-execution:") or len(execution_id) > 128 or "/" in execution_id:
                    self._json(400, {"error": {"code": "invalid_execution_id", "message": "Supply an exact Recipe execution ID returned by the execute endpoint."}})
                    return
                try:
                    runs = foundry.list_recipe_runs(execution_id)
                    if not runs:
                        self._json(404, {"error": {"code": "execution_not_found", "message": "No persisted Runs were found for this execution ID."}})
                        return
                    reports = {}
                    outputs = {}
                    execution_succeeded = all(run["status"] == "succeeded" for run in runs)
                    result = None
                    for run_index, run in enumerate(runs):
                        for report_id in run.get("validation_report_ids", []):
                            reports[report_id] = foundry.get_validation_report(report_id)
                        for output in run.get("outputs", []):
                            artifact_ref = output["artifact"]
                            artifact = foundry.get_artifact(artifact_ref["artifact_id"], artifact_ref["version"])
                            outputs[f"{run['run_id']}:{output['output_port']}"] = artifact
                            if execution_succeeded and run_index == len(runs) - 1 and artifact.get("media_type") == _ROUTE_MEDIA:
                                result = json.loads(foundry.read_artifact(artifact).decode("utf-8"))
                    self._json(200, {
                        "execution_id": execution_id,
                        "status": "succeeded" if execution_succeeded else "failed",
                        "recipe": runs[0].get("recipe"),
                        "runs": runs,
                        "validation_reports": reports,
                        "artifacts": outputs,
                        "result": result,
                    })
                except (FileNotFoundError, KeyError, ValueError) as error:
                    self._json(500, {"error": {"code": "execution_record_unavailable", "message": str(error)}})
                return
            if path == "/":
                self._json(200, {
                    "service": "tessellatum-foundry-gazette-reconstruction",
                    "status": "available",
                    "health": "/healthz",
                    "endpoints": {
                        "network_route": {"method": "POST", "path": "/v1/network/routes", "authentication": "Bearer token required"},
                        "network_route_source_backed": {"method": "POST", "path": "/v1/network/routes/source-backed", "authentication": "Bearer token required", "description": "Calculate an ORS candidate, then selectively acquire its OSM way IDs and restriction-member evidence."},
                        "gazette_parse": {"method": "POST", "path": "/v1/network/gazette/parse", "authentication": "Bearer token required"},
                        "gazette_reconstruct": {"method": "POST", "path": "/v1/network/gazette/reconstruct", "authentication": "Bearer token required"},
                        "gazette_review_create": {
                            "method": "POST",
                            "path": "/v1/network/gazette/reviews/create",
                            "authentication": "Bearer token required",
                        },
                        "gazette_review_decision": {
                            "method": "POST",
                            "path": "/v1/network/gazette/reviews/decisions",
                            "authentication": "Bearer token required",
                        },
                        "gazette_review_reconstruct": {
                            "method": "POST",
                            "path": "/v1/network/gazette/reviews/reconstruct",
                            "authentication": "Bearer token required",
                        },
                        "gazette_review_validate": {"method": "POST", "path": "/v1/network/gazette/reviews/validate", "authentication": "Bearer token required"},
                        "gazette_reconstruction_report": {"method": "GET", "path": "/v1/network/gazette/reports/{artifact_id}/{version}", "authentication": "Bearer token required"},
                        "gazette_place_review_create": {"method": "POST", "path": "/v1/network/gazette/places/reviews/create", "authentication": "Bearer token required"},
                        "gazette_place_review_decision": {"method": "POST", "path": "/v1/network/gazette/places/reviews/decisions", "authentication": "Bearer token required"},
                        "gazette_waypoints": {"method": "POST", "path": "/v1/network/gazette/waypoints/reconstruct", "authentication": "Bearer token required"},
                        "gazette_instruction_waypoints": {"method": "POST", "path": "/v1/network/gazette/waypoints/instructions/reconstruct", "authentication": "Bearer token required"},
                        "spatial_operation_plan": {"method": "POST", "path": "/v1/spatial/operations/plan", "authentication": "Bearer token required"},
                        "spatial_operation_execute": {"method": "POST", "path": "/v1/spatial/operations/execute", "authentication": "Bearer token required"},
                        "spatial_artifact_upload": {"method": "POST", "path": "/v1/spatial/artifacts", "authentication": "Bearer token required", "max_bytes": _MAX_ARTIFACT_UPLOAD_BYTES},
                        "spatial_artifact_inspect": {"method": "GET", "path": "/v1/spatial/artifacts/{artifact_id}/{version}/inspect", "authentication": "Bearer token required"},
                        "osm_acquisition": {"method": "POST", "path": "/v1/sources/openstreetmap/acquisitions", "authentication": "Bearer token required", "max_bbox_area_degrees": 0.25, "max_bbox_span_degrees": 0.5},
                        "osm_route_ways": {"method": "POST", "path": "/v1/sources/openstreetmap/route-ways", "authentication": "Bearer token required", "max_way_ids": 500},
                        "source_schematic_ingest": {"method": "POST", "path": "/v1/sources/schematics", "authentication": "Bearer token required", "max_bytes": _MAX_BODY_BYTES, "description": "Store extracted source text, draft spatial schematic and source-linked evidence records."},
                        "source_reconciliation_ingest": {"method": "POST", "path": "/v1/sources/reconciliations", "authentication": "Bearer token required", "max_bytes": _MAX_BODY_BYTES, "description": "Store an immutable cross-source candidate reconciliation linked to actor-owned source schematic Artifacts."},
                    },
                    "note": "This is an API service, not a browser application. POST endpoints require JSON and service credentials.",
                })
            elif path == "/healthz":
                self._json(200, {"status": "ok", "service": "foundry-network-route"})
            elif path == "/v1/spatial/operations":
                operations = []
                for capability in foundry.capabilities.list(category="vector"):
                    capability_id = capability["capability_id"]
                    directly_executable = capability_id == "vector.buffer"
                    recipe_step = capability_id == "vector.reproject"
                    operations.append({
                        "operation": capability_id,
                        "version": capability["version"],
                        "name": capability.get("name"),
                        "description": capability.get("description"),
                        "status": "available" if directly_executable else (
                            "available_as_recipe_step" if recipe_step else "registered_capability_only"
                        ),
                        "planning": "/v1/spatial/operations/plan" if directly_executable else None,
                        "execution": "/v1/spatial/operations/execute" if directly_executable else (
                            "registered Recipe execution" if recipe_step else None
                        ),
                        "input_ports": capability.get("input_ports", []),
                        "parameter_schema": capability.get("parameter_schema", {}),
                        "output_ports": capability.get("output_ports", []),
                        "preconditions": capability.get("preconditions", []),
                        "validation_requirements": capability.get("validation_requirements", []),
                    })
                self._json(200, {
                    "operations": operations,
                    "discovery_version": "1.1.0",
                    "catalog_source": "canonical_registered_capability_contracts",
                })
            else:
                self._json(404, {"error": {"code": "not_found", "message": "Endpoint not found."}})

        def do_POST(self) -> None:
            endpoint = urlsplit(self.path).path
            if endpoint not in {
                "/v1/network/routes",
                "/v1/network/routes/source-backed",
                "/v1/network/designs/preview",
                "/v1/network/designs/prepare",
                "/v1/network/gazette/parse",
                "/v1/network/gazette/reconstruct",
                "/v1/network/gazette/reviews/create",
                "/v1/network/gazette/reviews/decisions",
                "/v1/network/gazette/reviews/reconstruct",
                "/v1/network/gazette/reviews/validate",
                "/v1/network/gazette/places/reviews/create",
                "/v1/network/gazette/places/reviews/decisions",
                "/v1/network/gazette/waypoints/reconstruct",
                "/v1/network/gazette/waypoints/instructions/reconstruct",
                "/v1/spatial/operations/plan",
                "/v1/spatial/operations/execute",
                "/v1/spatial/artifacts",
                "/v1/sources/openstreetmap/acquisitions",
                "/v1/sources/openstreetmap/route-ways",
                "/v1/sources/schematics",
                "/v1/sources/reconciliations",
            }:
                self._json(404, {"error": {"code": "not_found", "message": "Endpoint not found."}})
                return
            supplied = self.headers.get("Authorization", "")
            expected = f"Bearer {api_token}"
            if not hmac.compare_digest(supplied, expected):
                self._json(
                    401,
                    {
                        "error": {
                            "code": "unauthorized",
                            "message": "Valid service credentials are required.",
                        }
                    },
                )
                return
            if endpoint == "/v1/spatial/artifacts":
                if self.headers.get_content_type() != _ROUTE_MEDIA:
                    self._json(415, {"error": {"code": "unsupported_media_type", "message": f"Send {_ROUTE_MEDIA}."}})
                    return
                if self.headers.get("Transfer-Encoding"):
                    self._json(400, {"error": {"code": "unsupported_transfer_encoding", "message": "Artifact uploads require a bounded Content-Length and do not accept Transfer-Encoding."}})
                    return
                raw_length = self.headers.get("Content-Length")
                try:
                    length = int(raw_length) if raw_length is not None else -1
                except ValueError:
                    length = -1
                if length < 1 or length > _MAX_ARTIFACT_UPLOAD_BYTES:
                    status = 413 if length > _MAX_ARTIFACT_UPLOAD_BYTES else 400
                    self._json(status, {"error": {"code": "invalid_content_length", "message": "Artifact upload must be between 1 byte and 20 MiB."}})
                    return
                crs_header = self.headers.get("X-Foundry-CRS", "").strip()
                if not crs_header:
                    self._json(400, {"error": {"code": "missing_crs", "message": "Supply the source coordinate reference system in X-Foundry-CRS."}})
                    return
                try:
                    payload = self.rfile.read(length)
                    if len(payload) != length:
                        raise ValueError("Artifact upload ended before the declared Content-Length.")
                    collection = json.loads(payload.decode("utf-8"))
                    if not isinstance(collection, dict) or collection.get("type") != "FeatureCollection" or not isinstance(collection.get("features"), list) or not collection["features"]:
                        raise ValueError("Upload must be a non-empty GeoJSON FeatureCollection.")
                    crs = CRS.from_user_input(crs_header)
                    artifact_role = self.headers.get("X-Foundry-Artifact-Role", "").strip() or None
                    if artifact_role not in {None, "place_gazetteer"}:
                        raise ValueError("X-Foundry-Artifact-Role supports only place_gazetteer or omission.")
                    if artifact_role == "place_gazetteer":
                        if not crs.equals(CRS.from_epsg(4326)):
                            raise ValueError("place_gazetteer uploads must declare EPSG:4326.")
                        if not all(self.headers.get(name, "").strip() for name in ("X-Foundry-Source-URI", "X-Foundry-License", "X-Foundry-Attribution")):
                            raise ValueError("place_gazetteer requires source URI, licence and attribution headers.")
                    authority = crs.to_authority(min_confidence=100)
                    crs_metadata = (
                        {"authority": authority[0], "code": int(authority[1]) if authority[1].isdigit() else authority[1]}
                        if authority else {"wkt2": crs.to_wkt(version="WKT2_2019")}
                    )
                    geometry_types = set()
                    bounds = None
                    null_count = 0
                    invalid_count = 0
                    for feature in collection["features"]:
                        if not isinstance(feature, dict) or feature.get("type") != "Feature":
                            raise ValueError("FeatureCollection contains a malformed Feature.")
                        geometry = feature.get("geometry")
                        if artifact_role == "place_gazetteer" and (
                            not isinstance(feature.get("id"), (str, int))
                            or isinstance(feature.get("id"), bool)
                            or not str(feature.get("id")).strip()
                            or not isinstance(geometry, dict) or geometry.get("type") != "Point"
                            or not isinstance(feature.get("properties"), dict)
                            or not isinstance(feature["properties"].get("name"), str)
                            or not feature["properties"]["name"].strip()
                        ):
                            raise ValueError("place_gazetteer features require a stable id, Point geometry and non-empty properties.name.")
                        if geometry is None:
                            null_count += 1
                            continue
                        if not isinstance(geometry, dict):
                            raise ValueError("Feature geometry must be a GeoJSON geometry object or null.")
                        parsed = shape(geometry)
                        geometry_types.add(parsed.geom_type)
                        if parsed.is_empty:
                            continue
                        if not parsed.is_valid:
                            invalid_count += 1
                        current = parsed.bounds
                        if not all(math.isfinite(value) for value in current):
                            raise ValueError("Geometry coordinates must be finite.")
                        bounds = current if bounds is None else (
                            min(bounds[0], current[0]), min(bounds[1], current[1]),
                            max(bounds[2], current[2]), max(bounds[3], current[3]),
                        )
                    if not geometry_types:
                        raise ValueError("FeatureCollection contains no non-null geometries.")
                    if bounds is None:
                        raise ValueError("FeatureCollection contains no non-empty geometries with usable bounds.")
                    rights = {}
                    source_uri = self.headers.get("X-Foundry-Source-URI", "").strip()
                    if source_uri:
                        parsed_uri = urlsplit(source_uri)
                        if parsed_uri.scheme not in {"http", "https"} or not parsed_uri.netloc:
                            raise ValueError("X-Foundry-Source-URI must be an absolute HTTP(S) URL.")
                        rights["source_uri"] = source_uri
                    license_id = self.headers.get("X-Foundry-License", "").strip()
                    attribution = self.headers.get("X-Foundry-Attribution", "").strip()
                    if license_id:
                        rights["license_id"] = license_id
                    if attribution:
                        rights["attribution"] = attribution
                    artifact = foundry.store_artifact(
                        artifact_id=f"upload.{uuid.uuid4().hex}",
                        version="1.0.0",
                        content=payload,
                        created_by="foundry-api-service",
                        media_type=_ROUTE_MEDIA,
                        format_name="GeoJSON FeatureCollection",
                        spatial={
                            "kind": "vector",
                            "crs": crs_metadata,
                            "bbox": list(bounds) if bounds is not None else None,
                            "geometry_types": sorted(geometry_types),
                        },
                        rights=rights or None,
                        metadata={
                            "ingest": "authenticated_spatial_artifact_upload",
                            **({"artifact_role": artifact_role} if artifact_role else {}),
                            "feature_count": len(collection["features"]),
                            "null_geometry_count": null_count,
                            "invalid_geometry_count": invalid_count,
                        },
                    )
                    self._json(201, {
                        "status": "stored",
                        "artifact": artifact,
                        "inspection": {
                            "feature_count": len(collection["features"]),
                            "geometry_types": sorted(geometry_types),
                            "bounds": list(bounds) if bounds is not None else None,
                            "null_geometry_count": null_count,
                            "invalid_geometry_count": invalid_count,
                            "content_checksum_recorded": bool(artifact.get("checksum")),
                        },
                    })
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, KeyError, GEOSException, CRSError) as error:
                    self._json(422, {"error": {"code": "spatial_artifact_upload_rejected", "message": str(error)}})
                return
            if self.headers.get_content_type() != "application/json":
                self._json(
                    415,
                    {
                        "error": {
                            "code": "unsupported_media_type",
                            "message": "Send application/json.",
                        }
                    },
                )
                return
            raw_length = self.headers.get("Content-Length")
            try:
                length = int(raw_length) if raw_length is not None else -1
            except ValueError:
                length = -1
            if length < 0 or length > _MAX_BODY_BYTES:
                status = 413 if length > _MAX_BODY_BYTES else 400
                self._json(
                    status,
                    {
                        "error": {
                            "code": "invalid_content_length",
                            "message": "Request body must be between 0 and 2 MiB.",
                        }
                    },
                )
                return
            try:
                body = self.rfile.read(length)
                request = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._json(
                    400,
                    {
                        "error": {
                            "code": "invalid_json",
                            "message": "Request body must be valid UTF-8 JSON.",
                        }
                    },
                )
                return
            if endpoint == "/v1/sources/schematics":
                try:
                    if not isinstance(request, dict) or set(request) != {
                        "actor_id", "file_name", "media_type", "extracted_text", "schematic"
                    }:
                        raise SourceSchematicError(
                            "Request must include the authenticated actor_id and source bundle fields."
                        )
                    actor_id = request.get("actor_id")
                    if (
                        not isinstance(actor_id, str) or not actor_id.strip()
                        or len(actor_id) > 255
                        or not re.fullmatch(r"[A-Za-z0-9._:-]{1,255}", actor_id)
                    ):
                        raise SourceSchematicError("actor_id must be a valid authenticated identity.")
                    source_bundle = {key: request[key] for key in (
                        "file_name", "media_type", "extracted_text", "schematic"
                    )}
                    result = persist_source_schematic(foundry, source_bundle, created_by=actor_id)
                    self._json(201, result)
                except SourceSchematicError as error:
                    self._json(422, {"error": {"code": "source_schematic_rejected", "message": str(error)}})
                except (ValueError, TypeError, KeyError) as error:
                    self._json(422, {"error": {"code": "source_schematic_rejected", "message": str(error)}})
                return
            if endpoint == "/v1/sources/reconciliations":
                try:
                    if not isinstance(request, dict) or set(request) != {
                        "actor_id", "sources", "reconciliation"
                    }:
                        raise SourceReconciliationError(
                            "Request must include the authenticated actor_id, sources and reconciliation."
                        )
                    actor_id = request.get("actor_id")
                    if (
                        not isinstance(actor_id, str) or not actor_id.strip()
                        or len(actor_id) > 255
                        or not re.fullmatch(r"[A-Za-z0-9._:-]{1,255}", actor_id)
                    ):
                        raise SourceReconciliationError("actor_id must be a valid authenticated identity.")
                    result = persist_source_reconciliation(
                        foundry,
                        {"sources": request["sources"], "reconciliation": request["reconciliation"]},
                        created_by=actor_id,
                    )
                    self._json(201 if result["created"] else 200, result)
                except SourceReconciliationError as error:
                    self._json(422, {"error": {"code": "source_reconciliation_rejected", "message": str(error)}})
                except (ValueError, TypeError, KeyError) as error:
                    self._json(422, {"error": {"code": "source_reconciliation_rejected", "message": str(error)}})
                return
            if endpoint == "/v1/network/gazette/places/reviews/create":
                if not isinstance(request, dict) or set(request) != {"parsed_route", "gazetteer_artifact"}:
                    self._json(400, {"error": {"code": "invalid_request", "message": "Request must contain parsed_route and gazetteer_artifact."}})
                    return
                reference = request.get("gazetteer_artifact")
                if not isinstance(reference, dict) or set(reference) != {"artifact_id", "version"} or not all(isinstance(reference.get(key), str) and reference[key].strip() for key in ("artifact_id", "version")):
                    self._json(400, {"error": {"code": "invalid_artifact_reference", "message": "gazetteer_artifact must contain artifact_id and version."}})
                    return
                try:
                    source_artifact = foundry.get_artifact(reference["artifact_id"], reference["version"])
                    rights = source_artifact.get("rights") or {}
                    if (
                        source_artifact.get("media_type") != _ROUTE_MEDIA
                        or source_artifact.get("spatial", {}).get("kind") != "vector"
                        or source_artifact.get("spatial", {}).get("crs") != _WGS84
                        or source_artifact.get("metadata", {}).get("artifact_role") != "place_gazetteer"
                        or not all(isinstance(rights.get(key), str) and rights[key].strip() for key in ("source_uri", "license_id", "attribution"))
                    ):
                        raise ValueError("gazetteer_artifact must be a rights-complete WGS84 place_gazetteer Artifact.")
                    collection = json.loads(foundry.read_artifact(source_artifact).decode("utf-8"))
                    if not isinstance(collection, dict) or collection.get("type") != "FeatureCollection" or not isinstance(collection.get("features"), list) or not collection["features"]:
                        raise ValueError("Gazetteer Artifact must contain a non-empty FeatureCollection.")
                    for feature in collection["features"]:
                        if (
                            not isinstance(feature, dict) or not isinstance(feature.get("id"), (str, int))
                            or isinstance(feature.get("id"), bool) or not str(feature["id"]).strip()
                            or not isinstance(feature.get("geometry"), dict) or feature["geometry"].get("type") != "Point"
                            or not isinstance(feature.get("properties"), dict)
                            or not isinstance(feature["properties"].get("name"), str)
                            or not feature["properties"]["name"].strip()
                        ):
                            raise ValueError("Every gazetteer feature requires a stable id, Point geometry and non-empty properties.name.")
                    queue = build_place_review_queue(
                        request["parsed_route"], collection,
                        gazetteer_artifact={
                            "artifact_id": source_artifact["artifact_id"],
                            "version": source_artifact["version"],
                            "checksum": source_artifact["checksum"]["value"],
                            "artifact_role": "place_gazetteer", "crs": _WGS84,
                        },
                    )
                    payload = json.dumps(queue, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    artifact = foundry.store_artifact(
                        artifact_id=f"gazette.place.review.{uuid.uuid4().hex}",
                        version="1.0.0", content=payload, created_by="foundry-api-service",
                        media_type="application/json", format_name="Foundry Gazette Place Review Queue JSON",
                        rights=source_artifact.get("rights"),
                        metadata={
                            "artifact_role": "gazette_place_review_queue",
                            "route_id": queue.get("route_id"),
                            "source_gazetteer_artifact": {
                                "artifact_id": source_artifact["artifact_id"],
                                "version": source_artifact["version"],
                                "checksum": source_artifact["checksum"]["value"],
                            },
                        },
                    )
                    self._json(201, {"status": "place_review_queue_created", "artifact": artifact,
                        "queue": queue, "readiness": place_review_readiness(queue),
                        "limitations": queue["limitations"]})
                except FileNotFoundError:
                    self._json(404, {"error": {"code": "gazetteer_artifact_not_found", "message": "The referenced gazetteer Artifact does not exist."}})
                except (ArtifactIntegrityError, UnicodeDecodeError, json.JSONDecodeError, GazetteRouteError, ValueError, TypeError, KeyError) as error:
                    self._json(422, {"error": {"code": "gazette_place_review_rejected", "message": str(error)}})
                return
            if endpoint == "/v1/network/gazette/places/reviews/decisions":
                required = {"queue_artifact", "entry_id", "source_id", "decision", "reviewer", "reviewed_at", "rationale"}
                if not isinstance(request, dict) or not required.issubset(request) or set(request) - required - {"max_snap_distance_m"}:
                    self._json(400, {"error": {"code": "invalid_request", "message": "Request must contain queue_artifact, entry_id, source_id, decision, reviewer, reviewed_at and rationale."}})
                    return
                reference = request.get("queue_artifact")
                if not isinstance(reference, dict) or set(reference) != {"artifact_id", "version"} or not all(isinstance(reference.get(key), str) and reference[key].strip() for key in ("artifact_id", "version")):
                    self._json(400, {"error": {"code": "invalid_artifact_reference", "message": "queue_artifact must contain artifact_id and version."}})
                    return
                try:
                    previous = foundry.get_artifact(reference["artifact_id"], reference["version"])
                    metadata = previous.get("metadata", {})
                    if previous.get("media_type") != "application/json" or metadata.get("artifact_role") != "gazette_place_review_queue":
                        raise ValueError("queue_artifact is not a Gazette place identity review queue.")
                    queue = json.loads(foundry.read_artifact(previous).decode("utf-8"))
                    updated = record_place_candidate_decision(
                        queue, entry_id=request["entry_id"], source_id=request["source_id"],
                        decision=request["decision"], reviewer=request["reviewer"],
                        reviewed_at=request["reviewed_at"], rationale=request["rationale"],
                        max_snap_distance_m=request.get("max_snap_distance_m", 50.0),
                    )
                    revision = int(metadata.get("review_revision", 0)) + 1
                    payload = json.dumps(updated, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    artifact = foundry.store_artifact(
                        artifact_id=f"gazette.place.review.snapshot.{uuid.uuid4().hex}",
                        version="1.0.0", content=payload, created_by="foundry-api-service",
                        media_type="application/json", format_name="Foundry Gazette Place Review Queue JSON",
                        rights=previous.get("rights"),
                        metadata={
                            **{key: value for key, value in metadata.items() if key not in {"review_status", "review_revision"}},
                            "artifact_role": "gazette_place_review_queue",
                            "review_status": updated["status"], "review_revision": revision,
                            "parent_queue_artifact": {
                                "artifact_id": previous["artifact_id"], "version": previous["version"],
                                "checksum": previous["checksum"]["value"],
                            },
                            "last_decision": {
                                "entry_id": request["entry_id"], "source_id": request["source_id"],
                                "decision": request["decision"], "reviewer": request["reviewer"],
                                "reviewed_at": request["reviewed_at"],
                            },
                        },
                    )
                    self._json(201, {"status": "decision_recorded", "artifact": artifact,
                        "queue": updated, "readiness": place_review_readiness(updated),
                        "limitations": [
                            "Decision snapshot is immutable and linked to its parent queue Artifact.",
                            "A selected identity becomes a geometry anchor only after a separate approve_anchor decision.",
                            "Reviewer identity must be derived by the trusted application from its authenticated session.",
                            "Place identity selection does not constrain geometry or approve the route.",
                        ]})
                except FileNotFoundError:
                    self._json(404, {"error": {"code": "place_review_queue_not_found", "message": "The referenced place review queue Artifact does not exist."}})
                except (ArtifactIntegrityError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, KeyError) as error:
                    self._json(422, {"error": {"code": "gazette_place_review_decision_rejected", "message": str(error)}})
                return
            if endpoint == "/v1/network/gazette/reviews/create":
                if (
                    not isinstance(request, dict)
                    or set(request) != {"parsed_route", "roads_artifact"}
                ):
                    self._json(400, {"error": {"code": "invalid_request", "message": "Request must contain parsed_route and roads_artifact."}})
                    return
                reference = request.get("roads_artifact")
                if (
                    not isinstance(reference, dict)
                    or set(reference) != {"artifact_id", "version"}
                    or not all(isinstance(reference[key], str) and reference[key].strip() for key in ("artifact_id", "version"))
                ):
                    self._json(400, {"error": {"code": "invalid_artifact_reference", "message": "roads_artifact must contain artifact_id and version."}})
                    return
                try:
                    roads_artifact = foundry.get_artifact(reference["artifact_id"], reference["version"])
                    roads_metadata = roads_artifact.get("metadata", {})
                    if (
                        roads_artifact.get("media_type") != _ROUTE_MEDIA
                        or roads_artifact.get("spatial", {}).get("kind") != "vector"
                        or roads_artifact.get("spatial", {}).get("crs") != _WGS84
                        or roads_metadata.get("artifact_role") != "derived_road_network"
                    ):
                        raise ValueError("roads_artifact must be a checksum-valid WGS84 Foundry OSM road network Artifact.")
                    network = json.loads(foundry.read_artifact(roads_artifact).decode("utf-8"))
                    resolved = resolve_road_names(request["parsed_route"], network, preserve_existing=True)
                    queues = build_direction_review_queues(resolved)
                    stored = []
                    for queue in queues:
                        payload = json.dumps(queue, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                        artifact = foundry.store_artifact(
                            artifact_id=f"gazette.review.{uuid.uuid4().hex}",
                            version="1.0.0",
                            content=payload,
                            created_by="foundry-api-service",
                            media_type="application/json",
                            format_name="Foundry Gazette Route Review Queue JSON",
                            rights=roads_artifact.get("rights"),
                            metadata={
                                "artifact_role": "gazette_route_review_queue",
                                "route_id": queue["route_id"],
                                "direction": queue["direction"],
                                "review_status": queue["status"],
                                "source_roads_artifact": {
                                    "artifact_id": roads_artifact["artifact_id"],
                                    "version": roads_artifact["version"],
                                    "checksum": roads_artifact["checksum"]["value"],
                                },
                                "source_acquisition_id": roads_metadata.get("acquisition_id"),
                            },
                        )
                        stored.append({
                            "artifact": artifact,
                            "readiness": route_review_readiness(queue),
                            "queue": queue,
                        })
                    self._json(201, {
                        "status": "review_queues_created",
                        "route_id": resolved["route"]["route_id"],
                        "road_name_resolution": resolved.get("resolution_summary", {}),
                        "directions": stored,
                        "source_roads_artifact": {
                            "artifact_id": roads_artifact["artifact_id"],
                            "version": roads_artifact["version"],
                            "checksum": roads_artifact["checksum"]["value"],
                        },
                        "limitations": [
                            "Each supplied direction has an independent queue; absent directions are not created.",
                            "Road-name candidates are not selected automatically.",
                            "Non-road instructions remain unresolved pending a suitable place/turn review workflow.",
                            "Queue creation does not construct geometry or approve a route.",
                        ],
                    })
                except FileNotFoundError:
                    self._json(404, {"error": {"code": "roads_artifact_not_found", "message": "The referenced roads Artifact does not exist."}})
                except (ArtifactIntegrityError, UnicodeDecodeError, json.JSONDecodeError, GazetteRouteError, ValueError, TypeError, KeyError) as error:
                    self._json(422, {"error": {"code": "gazette_review_queue_rejected", "message": str(error)}})
                return
            if endpoint == "/v1/network/gazette/reviews/reconstruct":
                if (
                    not isinstance(request, dict)
                    or not {"queue_artifact", "network_artifacts"}.issubset(request)
                    or set(request) - {"queue_artifact", "network_artifacts", "place_review_artifact"}
                ):
                    self._json(400, {"error": {"code": "invalid_request", "message": "Request must contain queue_artifact and network_artifacts, with optional place_review_artifact."}})
                    return
                try:
                    queue_ref = request["queue_artifact"]
                    if (
                        not isinstance(queue_ref, dict)
                        or set(queue_ref) != {"artifact_id", "version"}
                        or not all(isinstance(queue_ref[key], str) and queue_ref[key].strip() for key in ("artifact_id", "version"))
                    ):
                        raise ValueError("queue_artifact must contain artifact_id and version.")
                    queue_artifact = foundry.get_artifact(queue_ref["artifact_id"], queue_ref["version"])
                    queue_metadata = queue_artifact.get("metadata", {})
                    if queue_artifact.get("media_type") != "application/json" or queue_metadata.get("artifact_role") != "gazette_route_review_queue":
                        raise ValueError("queue_artifact is not a Gazette route review queue Artifact.")
                    queue = json.loads(foundry.read_artifact(queue_artifact).decode("utf-8"))
                    readiness = route_review_readiness(queue)
                    if not readiness["ready_for_network_reconstruction"]:
                        self._json(409, {
                            "error": {
                                "code": "review_incomplete",
                                "message": "Select one candidate for every road instruction before reconstruction.",
                                "readiness": readiness,
                            }
                        })
                        return
                    references = request["network_artifacts"]
                    if not isinstance(references, dict) or set(references) != {"roads", "restrictions"}:
                        raise ValueError("network_artifacts must contain roads and restrictions.")
                    def read_review_reference(value, role):
                        if (
                            not isinstance(value, dict)
                            or set(value) != {"artifact_id", "version"}
                            or not all(isinstance(value[key], str) and value[key].strip() for key in ("artifact_id", "version"))
                        ):
                            raise ValueError(role + " must contain artifact_id and version.")
                        artifact = foundry.get_artifact(value["artifact_id"], value["version"])
                        return artifact, foundry.read_artifact(artifact)
                    roads_artifact, roads_bytes = read_review_reference(references["roads"], "roads")
                    restrictions_artifact, restrictions_bytes = read_review_reference(references["restrictions"], "restrictions")
                    roads_metadata = roads_artifact.get("metadata", {})
                    restrictions_metadata = restrictions_artifact.get("metadata", {})
                    if (
                        roads_artifact.get("media_type") != _ROUTE_MEDIA
                        or roads_artifact.get("spatial", {}).get("kind") != "vector"
                        or roads_artifact.get("spatial", {}).get("crs") != _WGS84
                        or roads_metadata.get("artifact_role") != "derived_road_network"
                    ):
                        raise ValueError("roads Artifact must be a checksum-valid WGS84 Foundry road network.")
                    if (
                        restrictions_artifact.get("media_type") != "application/json"
                        or restrictions_metadata.get("artifact_role") != "turn_restriction_relations"
                    ):
                        raise ValueError("restrictions Artifact is not a Foundry OSM turn-restriction collection.")
                    acquisition_id = roads_metadata.get("acquisition_id")
                    if not acquisition_id or restrictions_metadata.get("acquisition_id") != acquisition_id:
                        raise ValueError("Road and restriction Artifacts must belong to the same OSM acquisition.")
                    queue_source = queue_metadata.get("source_roads_artifact", {})
                    if (
                        queue_source.get("artifact_id") != roads_artifact.get("artifact_id")
                        or queue_source.get("version") != roads_artifact.get("version")
                        or queue_source.get("checksum") != roads_artifact.get("checksum", {}).get("value")
                    ):
                        raise ValueError("Review queue was created against a different roads Artifact; create a new review queue.")
                    network = json.loads(roads_bytes.decode("utf-8"))
                    restrictions_document = json.loads(restrictions_bytes.decode("utf-8"))
                    if (
                        not isinstance(network, dict) or network.get("type") != "FeatureCollection"
                        or not isinstance(network.get("features"), list)
                        or not isinstance(restrictions_document, dict)
                        or restrictions_document.get("type") != "FeatureCollection"
                        or not isinstance(restrictions_document.get("features"), list)
                    ):
                        raise ValueError("Referenced OSM Artifacts do not contain valid FeatureCollections.")
                    executable, unresolved = _normalize_osm_turn_restrictions(restrictions_document["features"])
                    network["turn_restrictions"] = executable
                    network["metadata"] = {
                        "source": "OpenStreetMap",
                        "acquisition_id": acquisition_id,
                        "source_restriction_relation_count": len(restrictions_document["features"]),
                        "executable_turn_restriction_count": len(executable),
                        "unresolved_turn_restriction_count": len(unresolved),
                    }
                    route_spec = queue.get("route_specification")
                    if not isinstance(route_spec, dict) or not isinstance(route_spec.get("direction"), dict):
                        raise ValueError("Review queue is missing its preserved route direction specification.")
                    place_anchor_lineage = None
                    place_readiness = None
                    place_queue = None
                    approved_terminal_anchors = {}
                    approved_intermediate_anchors = []
                    if "place_review_artifact" in request:
                        place_ref = request["place_review_artifact"]
                        if (
                            not isinstance(place_ref, dict) or set(place_ref) != {"artifact_id", "version"}
                            or not all(isinstance(place_ref.get(key), str) and place_ref[key].strip() for key in ("artifact_id", "version"))
                        ):
                            raise ValueError("place_review_artifact must contain artifact_id and version.")
                        place_artifact = foundry.get_artifact(place_ref["artifact_id"], place_ref["version"])
                        place_metadata = place_artifact.get("metadata", {})
                        if place_artifact.get("media_type") != "application/json" or place_metadata.get("artifact_role") != "gazette_place_review_queue":
                            raise ValueError("place_review_artifact is not a Gazette place review queue Artifact.")
                        place_queue = json.loads(foundry.read_artifact(place_artifact).decode("utf-8"))
                        place_readiness = place_review_readiness(place_queue)
                        if (
                            place_queue.get("workflow") != "gazette-place-identity-review"
                            or place_queue.get("route_id") != queue.get("route_id")
                        ):
                            raise ValueError("Place review queue belongs to a different Gazette route or workflow.")
                        gazetteer_ref = place_metadata.get("source_gazetteer_artifact", {})
                        if place_queue.get("gazetteer_artifact", {}).get("artifact_id") != gazetteer_ref.get("artifact_id") or place_queue.get("gazetteer_artifact", {}).get("version") != gazetteer_ref.get("version") or place_queue.get("gazetteer_artifact", {}).get("checksum") != gazetteer_ref.get("checksum"):
                            raise ValueError("Place review queue content and Artifact metadata disagree on gazetteer lineage.")
                        gazetteer_artifact = foundry.get_artifact(gazetteer_ref.get("artifact_id", ""), gazetteer_ref.get("version", ""))
                        if (
                            gazetteer_artifact.get("checksum", {}).get("value") != gazetteer_ref.get("checksum")
                            or gazetteer_artifact.get("metadata", {}).get("artifact_role") != "place_gazetteer"
                            or gazetteer_artifact.get("spatial", {}).get("crs") != _WGS84
                            or not all(
                                isinstance(gazetteer_artifact.get("rights", {}).get(key), str)
                                and gazetteer_artifact["rights"][key].strip()
                                for key in ("source_uri", "license_id", "attribution")
                            )
                        ):
                            raise ValueError("Place review queue gazetteer lineage or rights are missing or no longer checksum-valid.")
                        for role in ("origin", "destination"):
                            entry = next((item for item in place_queue.get("entries", []) if item.get("entry_id") == f"terminal-{role}"), None)
                            if not isinstance(entry, dict) or not entry.get("selected_source_id"):
                                raise ValueError(f"Place review needs a selected {role} identity before terminal-constrained reconstruction.")
                            candidate = next((item for item in entry.get("candidates", []) if item.get("source_id") == entry["selected_source_id"]), None)
                            if not isinstance(candidate, dict) or candidate.get("anchor_approved") is not True:
                                raise ValueError(f"The selected {role} identity requires a separate approve_anchor decision.")
                            coordinates = candidate.get("coordinates")
                            tolerance = candidate.get("max_snap_distance_m")
                            if (
                                not isinstance(coordinates, list) or len(coordinates) != 2
                                or any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in coordinates)
                                or not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool) or not 0 < tolerance <= 1000
                            ):
                                raise ValueError(f"Approved {role} anchor has invalid coordinates or snap tolerance.")
                            review = candidate.get("review") or {}
                            approved_terminal_anchors[role] = {
                                "coordinates": coordinates, "source_id": candidate["source_id"],
                                "max_snap_distance_m": tolerance,
                                "review": review,
                            }
                        approved_intermediate_anchors = []
                        for item in place_queue.get("entries", []):
                            if (
                                item.get("role") in {"origin", "destination"}
                                or not str(item.get("entry_id", "")).startswith(f'{queue["direction"]}-')
                            ):
                                continue
                            approved_candidates = [
                                candidate for candidate in item.get("candidates", [])
                                if candidate.get("anchor_approved") is True
                            ]
                            if not approved_candidates:
                                continue
                            selected_id = item.get("selected_source_id")
                            if len(approved_candidates) != 1 or approved_candidates[0].get("source_id") != selected_id:
                                raise ValueError(f"Intermediate anchor {item.get('entry_id')} is approved but is not the uniquely selected identity.")
                            candidate = approved_candidates[0]
                            sequence = item.get("sequence")
                            coordinates = candidate.get("coordinates")
                            tolerance = candidate.get("max_snap_distance_m")
                            if (
                                isinstance(sequence, bool) or not isinstance(sequence, int)
                                or not isinstance(coordinates, list) or len(coordinates) != 2
                                or any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in coordinates)
                                or not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool) or not 0 < tolerance <= 1000
                            ):
                                raise ValueError(f"Approved intermediate anchor {item.get('entry_id')} has invalid sequence, coordinates or snap tolerance.")
                            approved_intermediate_anchors.append({
                                "entry_id": item["entry_id"],
                                "sequence": sequence,
                                "role": item.get("role"),
                                "gazette_text": item.get("gazette_text"),
                                "source_id": candidate["source_id"],
                                "coordinates": coordinates,
                                "max_snap_distance_m": tolerance,
                                "review": candidate.get("review") or {},
                            })
                        place_anchor_lineage = {
                            "artifact_id": place_artifact["artifact_id"],
                            "version": place_artifact["version"],
                            "checksum": place_artifact["checksum"]["value"],
                            "gazetteer_artifact": gazetteer_ref,
                            "approved_terminal_anchors": {
                                role: {
                                    "source_id": item["source_id"],
                                    "coordinates": item["coordinates"],
                                    "max_snap_distance_m": item["max_snap_distance_m"],
                                    "review": item["review"],
                                }
                                for role, item in approved_terminal_anchors.items()
                            },
                            "approved_intermediate_anchors": approved_intermediate_anchors,
                            "constraint_scope": (
                                "origin_destination_and_ordered_intermediate_instructions"
                                if approved_intermediate_anchors else "origin_and_destination_only"
                            ),
                        }
                    direction = json.loads(json.dumps(route_spec["direction"]))
                    # Anchor coordinates are trusted only when derived from the
                    # checksum-verified place-review Artifact and explicit decisions.
                    direction.pop("instruction_anchors", None)
                    if approved_intermediate_anchors:
                        direction["instruction_anchors"] = approved_intermediate_anchors
                    selected_by_id = {
                        item["instruction_id"]: item["selected_source_id"]
                        for item in queue["instructions"]
                    }
                    for sequence, instruction in enumerate(direction.get("instructions", [])):
                        instruction_id = f'{queue["direction"]}-{sequence:04d}'
                        if instruction.get("instruction_type") != "road":
                            continue
                        selected = selected_by_id.get(instruction_id)
                        if not selected:
                            raise ValueError("A required road instruction has no analyst-selected source feature.")
                        instruction["matches"] = [{"feature_id": selected}]
                        instruction["resolution_status"] = "matched"
                    route_metadata = json.loads(json.dumps(route_spec.get("route", {})))
                    for untrusted_anchor_field in ("origin_anchor", "destination_anchor", "instruction_anchors"):
                        route_metadata.pop(untrusted_anchor_field, None)
                    parsed_route = {
                        "source": route_spec.get("source", {}),
                        "route": route_metadata,
                        "directions": [direction],
                    }
                    if approved_terminal_anchors:
                        parsed_route["route"]["origin_anchor"] = approved_terminal_anchors["origin"]
                        parsed_route["route"]["destination_anchor"] = approved_terminal_anchors["destination"]
                    result = reconstruct_gazette_route(parsed_route, network)
                    if place_anchor_lineage:
                        result["place_anchor_constraints"] = place_anchor_lineage
                    result["review_readiness"] = readiness
                    result["review_queue_lineage"] = {
                        "artifact_id": queue_artifact["artifact_id"],
                        "version": queue_artifact["version"],
                        "checksum": queue_artifact["checksum"]["value"],
                        "review_revision": queue_metadata.get("review_revision", 0),
                        "parent_queue_artifact": queue_metadata.get("parent_queue_artifact"),
                    }
                    result["network_source_lineage"] = {
                        "acquisition_id": acquisition_id,
                        "roads": {
                            "artifact_id": roads_artifact["artifact_id"],
                            "version": roads_artifact["version"],
                            "checksum": roads_artifact["checksum"]["value"],
                        },
                        "restrictions": {
                            "artifact_id": restrictions_artifact["artifact_id"],
                            "version": restrictions_artifact["version"],
                            "checksum": restrictions_artifact["checksum"]["value"],
                        },
                        "licence": roads_artifact.get("rights", {}).get("license_id"),
                        "attribution": roads_artifact.get("rights", {}).get("attribution"),
                    }
                    resolved_place_instruction_ids = {
                        item["entry_id"] for item in approved_intermediate_anchors
                    }
                    unresolved_non_road = [
                        instruction_id for instruction_id in readiness["unresolved_non_road_instruction_ids"]
                        if instruction_id not in resolved_place_instruction_ids
                    ]
                    result["review_readiness"] = {
                        **readiness,
                        "resolved_non_road_instruction_ids": sorted(resolved_place_instruction_ids),
                        "unresolved_non_road_instruction_ids": unresolved_non_road,
                        "ready_for_complete_route": not readiness["unresolved_instruction_ids"] and not unresolved_non_road,
                    }
                    if place_readiness is not None:
                        result["place_review_readiness"] = place_readiness
                    result["completeness_status"] = (
                        "road_candidate_only_non_road_instructions_unresolved"
                        if unresolved_non_road
                        else "all_instruction_types_resolved_before_network_validation"
                    )
                    result["review_requirements"] = list(result.get("review_requirements", [])) + [
                        "Analyst-selected road features constrain this candidate; they do not prove legal bus access or Gazette conformity.",
                        "Unresolved landmarks, junctions or termini are retained as explicit completeness gaps.",
                        "Candidate geometry requires independent continuity, direction, restriction and access validation; route approval remains separate.",
                        "The supplied queue Artifact is an immutable snapshot; the trusted application must ensure it is the current review revision before submission.",
                    ]
                    payload = json.dumps(result["candidate_geometry"], ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    candidate_artifact = foundry.store_artifact(
                        artifact_id=f"gazette.candidate.{uuid.uuid4().hex}",
                        version="1.0.0",
                        content=payload,
                        created_by="foundry-api-service",
                        media_type=_ROUTE_MEDIA,
                        format_name="Foundry Gazette Candidate Geometry FeatureCollection",
                        spatial={"kind": "vector", "crs": _WGS84, "geometry_types": ["LineString"]},
                        rights=roads_artifact.get("rights"),
                        metadata={
                            "artifact_role": "gazette_route_candidate_geometry",
                            "route_id": queue["route_id"],
                            "direction": queue["direction"],
                            "review_queue_artifact": result["review_queue_lineage"],
                            **({"place_anchor_constraints": place_anchor_lineage} if place_anchor_lineage else {}),
                            "roads_artifact": result["network_source_lineage"]["roads"],
                            "restrictions_artifact": result["network_source_lineage"]["restrictions"],
                            "candidate_status": result["status"],
                            "geometry_is_operationally_verified": False,
                            "route_approval_status": "not_approved",
                        },
                    )
                    result["candidate_geometry_artifact"] = candidate_artifact
                    candidate_reference = {
                        "artifact_id": candidate_artifact["artifact_id"],
                        "version": candidate_artifact["version"],
                        "checksum": candidate_artifact["checksum"]["value"],
                    }
                    report_document = json.loads(json.dumps(result))
                    report_document.pop("candidate_geometry", None)
                    report_document["candidate_geometry_artifact"] = candidate_reference
                    report_document["route_id"] = queue["route_id"]
                    report_document["direction"] = queue["direction"]
                    report_document["report_type"] = "gazette_route_reconstruction"
                    report_document["report_version"] = "1.0.0"
                    report_document["route_approval_status"] = "not_approved"
                    for direction_result in report_document.get("directions", []):
                        direction_result.pop("geometry", None)
                    report_payload = json.dumps(
                        report_document, ensure_ascii=False, allow_nan=False,
                        sort_keys=True, separators=(",", ":"),
                    ).encode("utf-8")
                    report_artifact = foundry.store_artifact(
                        artifact_id=f"gazette.reconstruction.report.{uuid.uuid4().hex}",
                        version="1.0.0",
                        content=report_payload,
                        created_by="foundry-api-service",
                        media_type="application/json",
                        format_name="Foundry Gazette Route Reconstruction Report JSON",
                        rights=roads_artifact.get("rights"),
                        metadata={
                            "artifact_role": "gazette_route_reconstruction_report",
                            "route_id": queue["route_id"],
                            "direction": queue["direction"],
                            "candidate_artifact": candidate_reference,
                            "review_queue_artifact": result["review_queue_lineage"],
                            "roads_artifact": result["network_source_lineage"]["roads"],
                            "restrictions_artifact": result["network_source_lineage"]["restrictions"],
                            "place_anchor_constraints": place_anchor_lineage,
                            "report_status": result["status"],
                            "route_approval_status": "not_approved",
                        },
                    )
                    result["reconstruction_report_artifact"] = report_artifact
                    self._json(200, result)
                except FileNotFoundError:
                    self._json(404, {"error": {"code": "review_or_network_artifact_not_found", "message": "A referenced review or network Artifact does not exist."}})
                except (ArtifactIntegrityError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, KeyError, GazetteGraphError) as error:
                    self._json(422, {"error": {"code": "reviewed_reconstruction_rejected", "message": str(error)}})
                return
            if endpoint == "/v1/network/gazette/reviews/validate":
                if not isinstance(request, dict) or set(request) != {"candidate_artifact"}:
                    self._json(400, {"error": {"code": "invalid_request", "message": "Request must contain candidate_artifact."}})
                    return
                reference = request.get("candidate_artifact")
                if (
                    not isinstance(reference, dict)
                    or set(reference) != {"artifact_id", "version"}
                    or not all(isinstance(reference[key], str) and reference[key].strip() for key in ("artifact_id", "version"))
                ):
                    self._json(400, {"error": {"code": "invalid_artifact_reference", "message": "candidate_artifact must contain artifact_id and version."}})
                    return
                try:
                    candidate_artifact = foundry.get_artifact(reference["artifact_id"], reference["version"])
                    candidate_metadata = candidate_artifact.get("metadata", {})
                    if (
                        candidate_artifact.get("media_type") != _ROUTE_MEDIA
                        or candidate_metadata.get("artifact_role") != "gazette_route_candidate_geometry"
                        or candidate_artifact.get("spatial", {}).get("crs") != _WGS84
                    ):
                        raise ValueError("candidate_artifact is not a WGS84 Gazette candidate geometry Artifact.")
                    candidate = json.loads(foundry.read_artifact(candidate_artifact).decode("utf-8"))
                    roads_reference = candidate_metadata.get("roads_artifact", {})
                    if not isinstance(roads_reference, dict) or not all(
                        isinstance(roads_reference.get(key), str) and roads_reference[key].strip()
                        for key in ("artifact_id", "version", "checksum")
                    ):
                        raise ValueError("Candidate Artifact is missing immutable roads Artifact lineage.")
                    roads_artifact = foundry.get_artifact(roads_reference["artifact_id"], roads_reference["version"])
                    if roads_artifact.get("checksum", {}).get("value") != roads_reference["checksum"]:
                        raise ValueError("Candidate Artifact roads checksum does not match the referenced source Artifact.")
                    if (
                        roads_artifact.get("media_type") != _ROUTE_MEDIA
                        or roads_artifact.get("spatial", {}).get("crs") != _WGS84
                        or roads_artifact.get("metadata", {}).get("artifact_role") != "derived_road_network"
                    ):
                        raise ValueError("Referenced roads Artifact is not a WGS84 Foundry derived road network.")
                    roads = json.loads(foundry.read_artifact(roads_artifact).decode("utf-8"))
                    required_place_anchors = None
                    place_constraints = candidate_metadata.get("place_anchor_constraints")
                    if place_constraints is not None:
                        required_place_anchors = build_required_place_anchor_sequence(
                            place_constraints, candidate_metadata.get("direction")
                        )
                    report = validate_gazette_candidate(
                        candidate, roads, required_place_anchors=required_place_anchors
                    )
                    restrictions_reference = candidate_metadata.get("restrictions_artifact")
                    if not isinstance(restrictions_reference, dict) or not all(
                        isinstance(restrictions_reference.get(key), str) and restrictions_reference[key].strip()
                        for key in ("artifact_id", "version", "checksum")
                    ):
                        raise ValueError("Candidate Artifact is missing immutable turn-restriction Artifact lineage.")
                    restrictions_artifact = foundry.get_artifact(
                        restrictions_reference["artifact_id"], restrictions_reference["version"]
                    )
                    if restrictions_artifact.get("checksum", {}).get("value") != restrictions_reference["checksum"]:
                        raise ValueError("Candidate Artifact restriction checksum does not match the referenced source Artifact.")
                    roads_acquisition = roads_artifact.get("metadata", {}).get("acquisition_id")
                    restrictions_metadata = restrictions_artifact.get("metadata", {})
                    if (
                        restrictions_artifact.get("media_type") != "application/json"
                        or restrictions_metadata.get("artifact_role") != "turn_restriction_relations"
                        or not roads_acquisition
                        or restrictions_metadata.get("acquisition_id") != roads_acquisition
                    ):
                        raise ValueError("Candidate roads and turn-restriction Artifacts must be the exact pair from one OSM acquisition.")
                    restriction_payload = json.loads(foundry.read_artifact(restrictions_artifact).decode("utf-8"))
                    if (
                        not isinstance(restriction_payload, dict)
                        or restriction_payload.get("type") != "FeatureCollection"
                        or not isinstance(restriction_payload.get("features"), list)
                    ):
                        raise ValueError("Referenced turn-restriction Artifact is not a relation FeatureCollection.")
                    normalized_restrictions, unresolved_restrictions = _normalize_osm_turn_restrictions(
                        restriction_payload["features"]
                    )
                    direction = candidate_metadata.get("direction")
                    graph_anchor_input = (
                        build_place_anchor_graph_input(place_constraints, direction)
                        if place_constraints is not None else {}
                    )
                    graph_validation = validate_gazette_route_graph(
                        candidate, roads, normalized_restrictions,
                        anchor_input=graph_anchor_input, direction=direction,
                    )
                    report["graph_path_validation"] = graph_validation
                    report["turn_restriction_source_diagnostics"] = {
                        "source_relation_count": len(restriction_payload["features"]),
                        "executable_restriction_count": len(normalized_restrictions),
                        "unresolved_source_relation_count": len(unresolved_restrictions),
                        "unresolved_relations": unresolved_restrictions,
                        "acquisition_id": roads_acquisition,
                    }
                    report["checks"].update({
                        "directed_network_path_valid": graph_validation["passed"],
                        "turn_restrictions_respected": graph_validation["checks"]["turn_restrictions_respected"],
                        "bus_access_allowed": graph_validation["checks"]["bus_access_allowed"],
                        "derived_edge_sequence_contiguous": graph_validation["checks"]["edge_sequence_is_contiguous"],
                        "candidate_geometry_matches_derived_edges": graph_validation["checks"]["candidate_geometry_matches_derived_edges"],
                    })
                    report["issues"].extend(graph_validation["issues"])
                    report["review_requirements"] = list(report.get("review_requirements", [])) + graph_validation["review_requirements"]
                    report["limitations"].extend([
                        "Directed-edge validation replays only supported via-node restriction relations present in the paired source Artifact.",
                        "Unknown one-way or bus-access metadata and incomplete restriction relations require human review; they are not proof of permission or absence of restrictions.",
                    ])
                    if unresolved_restrictions:
                        report["review_requirements"].append(
                            "Some source turn-restriction relations are incomplete or unsupported and require manual review."
                        )
                    if not restriction_payload["features"]:
                        report["review_requirements"].append(
                            "No turn-restriction relations were present in this extract; absence is not evidence that no restriction exists."
                        )
                    report["passed"] = report["passed"] and graph_validation["passed"]
                    report["status"] = "passed_structural_source_checks" if report["passed"] else "failed_or_incomplete"
                    report_payload = json.dumps(
                        report, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
                    ).encode("utf-8")
                    report_artifact = foundry.store_artifact(
                        artifact_id=f"gazette.validation.{uuid.uuid4().hex}",
                        version="1.0.0",
                        content=report_payload,
                        created_by="foundry-api-service",
                        media_type="application/json",
                        format_name="Foundry Gazette Candidate Validation Report JSON",
                        rights=roads_artifact.get("rights"),
                        metadata={
                            "artifact_role": "gazette_route_validation_report",
                            "candidate_artifact": {
                                "artifact_id": candidate_artifact["artifact_id"],
                                "version": candidate_artifact["version"],
                                "checksum": candidate_artifact["checksum"]["value"],
                            },
                            "roads_artifact": roads_reference,
                            "restrictions_artifact": restrictions_reference,
                            "turn_restriction_source_diagnostics": report["turn_restriction_source_diagnostics"],
                            "validation_status": report["status"],
                            "route_approval_status": "not_approved",
                        },
                    )
                    self._json(200, {
                        "validation": report,
                        "validation_report_artifact": report_artifact,
                        "candidate_artifact": {
                            "artifact_id": candidate_artifact["artifact_id"],
                            "version": candidate_artifact["version"],
                            "checksum": candidate_artifact["checksum"]["value"],
                        },
                        "limitations": [
                            "This endpoint independently rebuilds the directed graph from the exact roads Artifact and checks the ordered derived-edge path against supported sourced turn restrictions.",
                            "Incomplete or unsupported restriction relations remain manual-review evidence; an empty relation set does not prove unrestricted movement.",
                            "A passing result is not a route approval or proof of legal bus access or operational suitability.",
                            "The trusted application must keep this report linked to the current review revision.",
                        ],
                    })
                except FileNotFoundError:
                    self._json(404, {"error": {"code": "candidate_or_source_artifact_not_found", "message": "A referenced candidate or source Artifact does not exist."}})
                except (ArtifactIntegrityError, UnicodeDecodeError, json.JSONDecodeError, GazetteValidationError, ValueError, TypeError, KeyError) as error:
                    self._json(422, {"error": {"code": "gazette_candidate_validation_rejected", "message": str(error)}})
                return
            if endpoint == "/v1/network/gazette/reviews/decisions":
                if (
                    not isinstance(request, dict)
                    or set(request) != {"queue_artifact", "instruction_id", "source_id", "decision", "reviewer", "reviewed_at", "rationale"}
                ):
                    self._json(400, {"error": {"code": "invalid_request", "message": "Request must contain queue_artifact, instruction_id, source_id, decision, reviewer, reviewed_at and rationale."}})
                    return
                reference = request.get("queue_artifact")
                if (
                    not isinstance(reference, dict)
                    or set(reference) != {"artifact_id", "version"}
                    or not all(isinstance(reference[key], str) and reference[key].strip() for key in ("artifact_id", "version"))
                ):
                    self._json(400, {"error": {"code": "invalid_artifact_reference", "message": "queue_artifact must contain artifact_id and version."}})
                    return
                try:
                    previous = foundry.get_artifact(reference["artifact_id"], reference["version"])
                    metadata = previous.get("metadata", {})
                    if previous.get("media_type") != "application/json" or metadata.get("artifact_role") != "gazette_route_review_queue":
                        raise ValueError("queue_artifact is not a Foundry Gazette route review queue.")
                    queue = json.loads(foundry.read_artifact(previous).decode("utf-8"))
                    updated = record_candidate_decision(
                        queue,
                        instruction_id=request["instruction_id"],
                        source_id=request["source_id"],
                        decision=request["decision"],
                        reviewer=request["reviewer"],
                        reviewed_at=request["reviewed_at"],
                        rationale=request["rationale"],
                    )
                    revision = int(metadata.get("review_revision", 0)) + 1
                    payload = json.dumps(updated, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    artifact = foundry.store_artifact(
                        artifact_id=f"gazette.review.snapshot.{uuid.uuid4().hex}",
                        version="1.0.0",
                        content=payload,
                        created_by="foundry-api-service",
                        media_type="application/json",
                        format_name="Foundry Gazette Route Review Queue JSON",
                        rights=previous.get("rights"),
                        metadata={
                            **{key: value for key, value in metadata.items() if key not in {"review_status", "review_revision"}},
                            "artifact_role": "gazette_route_review_queue",
                            "review_status": updated["status"],
                            "review_revision": revision,
                            "parent_queue_artifact": {
                                "artifact_id": previous["artifact_id"],
                                "version": previous["version"],
                                "checksum": previous["checksum"]["value"],
                            },
                            "last_decision": {
                                "instruction_id": request["instruction_id"],
                                "source_id": request["source_id"],
                                "decision": request["decision"],
                                "reviewer": request["reviewer"],
                                "reviewed_at": request["reviewed_at"],
                            },
                        },
                    )
                    self._json(201, {
                        "status": "decision_recorded",
                        "artifact": artifact,
                        "readiness": route_review_readiness(updated),
                        "queue": updated,
                        "limitations": [
                            "This decision snapshot is immutable and links to its parent queue Artifact.",
                            "Reviewer identity must be supplied by the trusted application from its authenticated session; do not accept an untrusted browser-supplied identity.",
                            "Instruction selection is not network validation or route approval.",
                        ],
                    })
                except FileNotFoundError:
                    self._json(404, {"error": {"code": "review_queue_not_found", "message": "The referenced review queue Artifact does not exist."}})
                except (ArtifactIntegrityError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, KeyError) as error:
                    self._json(422, {"error": {"code": "gazette_review_decision_rejected", "message": str(error)}})
                return
            if endpoint == "/v1/sources/openstreetmap/route-ways":
                if not isinstance(request, dict) or set(request) != {"osm_way_ids"}:
                    self._json(400, {"error": {"code": "invalid_request", "message": "Request must contain only osm_way_ids from a routing-provider result."}})
                    return
                try:
                    extract = acquire_current_ways(
                        request["osm_way_ids"],
                        endpoint=overpass_endpoint,
                        timeout=30.0,
                        transport=osm_transport,
                    )
                    archived = osm_archive.persist(extract, created_by="foundry-api-service")
                    self._json(201, {
                        "status": "acquired",
                        "acquisition": extract.acquisition,
                        "artifacts": {
                            key: {"artifact_id": archived[key]["artifact_id"], "version": archived[key]["version"], "checksum": archived[key]["checksum"]}
                            for key in ("raw", "roads", "restrictions", "manifest")
                        },
                        "evidence": {
                            "source": {"record_id": archived["source_record"]["record_id"], "version": archived["source_record"]["version"]},
                            "acquisition": {"record_id": archived["acquisition_record"]["record_id"], "version": archived["acquisition_record"]["version"]},
                        },
                        "review": {
                            "status": "route_scoped_source_acquired_not_network_approved",
                            "warnings": [
                                "Requested route way IDs, referencing restriction relations, and their way members were queried.",
                                "Supporting restriction-member ways are evidence only; alternative route roads are not acquired.",
                                "Missing requested way IDs are reported; they are not substituted.",
                                "OSM tags and geometry are evidence, not proof of legal or operational bus access.",
                            ],
                        },
                    })
                except ValueError as error:
                    self._json(422, {"error": {"code": "invalid_osm_way_ids", "message": str(error)}})
                except OpenStreetMapAcquisitionError:
                    self._json(502, {"error": {"code": "osm_provider_unavailable_or_incomplete", "message": "The configured Overpass provider did not return a complete, valid response. No acquisition was archived."}})
                except Exception:
                    self._json(500, {"error": {"code": "osm_archive_failed", "message": "Foundry could not persist the route-scoped OSM acquisition and evidence records."}})
                return
            if endpoint == "/v1/sources/openstreetmap/acquisitions":
                if not isinstance(request, dict) or set(request) != {"bbox"} or not isinstance(request.get("bbox"), dict) or set(request["bbox"]) != {"west", "south", "east", "north"}:
                    self._json(400, {"error": {"code": "invalid_request", "message": "Request must contain only bbox with west, south, east and north WGS84 coordinates."}})
                    return
                try:
                    bbox = BoundingBox(**request["bbox"])
                    extract = acquire_current_roads(
                        bbox,
                        endpoint=overpass_endpoint,
                        timeout=30.0,
                        transport=osm_transport,
                    )
                    archived = osm_archive.persist(extract, created_by="foundry-api-service")
                    self._json(201, {
                        "status": "acquired",
                        "acquisition": extract.acquisition,
                        "artifacts": {
                            key: {"artifact_id": archived[key]["artifact_id"], "version": archived[key]["version"], "checksum": archived[key]["checksum"]}
                            for key in ("raw", "roads", "restrictions", "manifest")
                        },
                        "evidence": {
                            "source": {"record_id": archived["source_record"]["record_id"], "version": archived["source_record"]["version"]},
                            "acquisition": {"record_id": archived["acquisition_record"]["record_id"], "version": archived["acquisition_record"]["version"]},
                        },
                        "review": {
                            "status": "source_acquired_not_network_approved",
                            "warnings": [
                                "OSM tags and geometry are evidence, not proof of legal or operational access.",
                                "Bounding-box queries may omit turn-restriction members outside the requested area.",
                                "Review coverage, topology, positional accuracy and ODbL obligations before downstream use."
                            ]
                        }
                    })
                except ValueError as error:
                    self._json(422, {"error": {"code": "invalid_acquisition_area", "message": str(error)}})
                except OpenStreetMapAcquisitionError:
                    self._json(502, {"error": {"code": "osm_provider_unavailable_or_incomplete", "message": "The configured Overpass provider did not return a complete, valid response. No acquisition was archived."}})
                except Exception:
                    self._json(500, {"error": {"code": "osm_archive_failed", "message": "Foundry could not persist the OSM acquisition and evidence records."}})
                return
            if endpoint == "/v1/spatial/operations/execute":
                if not isinstance(request, dict):
                    self._json(400, {"error": {"code": "invalid_request", "message": "Request body must be an object."}})
                    return
                self._execute_buffer(request)
                return
            if endpoint == "/v1/spatial/operations/plan":
                allowed = {"operation", "features", "input_crs", "distance", "unit"}
                required = {"operation", "features", "input_crs", "distance"}
                if (not isinstance(request, dict) or required - set(request) or set(request) - allowed):
                    self._json(400, {"error": {"code": "invalid_request", "message": "Request requires operation, features, input_crs and distance; unit is optional."}})
                    return
                if request["operation"] != "vector.buffer":
                    self._json(400, {"error": {"code": "unsupported_operation", "message": "Only vector.buffer planning is currently supported."}})
                    return
                try:
                    plan = plan_vector_buffer(request["features"], input_crs=request["input_crs"], distance=request["distance"], unit=request.get("unit", "metres"))
                    self._json(200, {"status": "planned", "plan": plan})
                except (SpatialOperationPlanningError, TypeError) as error:
                    self._json(422, {"error": {"code": "spatial_operation_not_plannable", "message": str(error)}})
                return
            if endpoint == "/v1/network/gazette/waypoints/reconstruct":
                if not isinstance(request, dict) or set(request) != {"parsed_route", "network"}:
                    self._json(400, {
                        "error": {
                            "code": "invalid_request",
                            "message": "Request must contain parsed_route and network.",
                        }
                    })
                    return
                try:
                    result = reconstruct_waypoint_segments(
                        request["parsed_route"], request["network"]
                    )
                    self._json(200, result)
                except (ValueError, TypeError) as error:
                    self._json(400, {
                        "error": {"code": "invalid_gazette_waypoints", "message": str(error)}
                    })
                return
            if endpoint == "/v1/network/gazette/waypoints/instructions/reconstruct":
                if not isinstance(request, dict) or set(request) != {"parsed_route", "network"}:
                    self._json(400, {
                        "error": {
                            "code": "invalid_request",
                            "message": "Request must contain parsed_route and network.",
                        }
                    })
                    return
                try:
                    result = reconstruct_instruction_waypoint_segments(
                        request["parsed_route"], request["network"]
                    )
                    self._json(200, result)
                except (ValueError, TypeError) as error:
                    self._json(400, {
                        "error": {"code": "invalid_gazette_waypoint_instructions", "message": str(error)}
                    })
                return
            if endpoint == "/v1/network/gazette/reconstruct":
                if (
                    not isinstance(request, dict)
                    or "parsed_route" not in request
                    or set(request) not in (
                        {"parsed_route", "network"},
                        {"parsed_route", "network_artifacts"},
                    )
                ):
                    self._json(400, {
                        "error": {
                            "code": "invalid_request",
                            "message": "Request must contain parsed_route and exactly one of network or network_artifacts.",
                        }
                    })
                    return
                network = request.get("network")
                artifact_lineage = None
                if "network_artifacts" in request:
                    references = request["network_artifacts"]
                    if (
                        not isinstance(references, dict)
                        or set(references) != {"roads", "restrictions"}
                    ):
                        self._json(400, {
                            "error": {
                                "code": "invalid_network_artifacts",
                                "message": "network_artifacts must contain roads and restrictions Artifact references.",
                            }
                        })
                        return
                    try:
                        def read_reference(value, role):
                            if (
                                not isinstance(value, dict)
                                or set(value) != {"artifact_id", "version"}
                                or not all(
                                    isinstance(value[key], str) and value[key].strip()
                                    for key in ("artifact_id", "version")
                                )
                            ):
                                raise ValueError(f"{role} must contain artifact_id and version.")
                            artifact = foundry.get_artifact(value["artifact_id"], value["version"])
                            return artifact, foundry.read_artifact(artifact)

                        roads_artifact, roads_bytes = read_reference(references["roads"], "roads")
                        restrictions_artifact, restrictions_bytes = read_reference(
                            references["restrictions"], "restrictions"
                        )
                        roads_metadata = roads_artifact.get("metadata", {})
                        restrictions_metadata = restrictions_artifact.get("metadata", {})
                        if (
                            roads_artifact.get("media_type") != _ROUTE_MEDIA
                            or roads_artifact.get("spatial", {}).get("kind") != "vector"
                            or roads_artifact.get("spatial", {}).get("crs") != _WGS84
                            or roads_metadata.get("artifact_role") != "derived_road_network"
                        ):
                            raise ValueError("roads Artifact must be a checksum-valid WGS84 Foundry road network.")
                        if (
                            restrictions_artifact.get("media_type") != "application/json"
                            or restrictions_metadata.get("artifact_role") != "turn_restriction_relations"
                        ):
                            raise ValueError("restrictions Artifact is not a Foundry OSM turn-restriction collection.")
                        acquisition_id = roads_metadata.get("acquisition_id")
                        if not acquisition_id or restrictions_metadata.get("acquisition_id") != acquisition_id:
                            raise ValueError("Road and restriction Artifacts must belong to the same OSM acquisition.")
                        network = json.loads(roads_bytes.decode("utf-8"))
                        restrictions_document = json.loads(restrictions_bytes.decode("utf-8"))
                        if (
                            not isinstance(network, dict)
                            or network.get("type") != "FeatureCollection"
                            or not isinstance(network.get("features"), list)
                            or not isinstance(restrictions_document, dict)
                            or restrictions_document.get("type") != "FeatureCollection"
                            or not isinstance(restrictions_document.get("features"), list)
                        ):
                            raise ValueError("Referenced OSM Artifacts do not contain valid FeatureCollections.")
                        source_restrictions = restrictions_document["features"]
                        executable_restrictions, unresolved_restrictions = (
                            _normalize_osm_turn_restrictions(source_restrictions)
                        )
                        network["turn_restrictions"] = executable_restrictions
                        network["metadata"] = {
                            "source": "OpenStreetMap",
                            "acquisition_id": acquisition_id,
                            "source_restriction_relation_count": len(source_restrictions),
                            "executable_turn_restriction_count": len(executable_restrictions),
                            "unresolved_turn_restriction_count": len(unresolved_restrictions),
                        }
                        artifact_lineage = {
                            "acquisition_id": acquisition_id,
                            "roads": {
                                "artifact_id": roads_artifact["artifact_id"],
                                "version": roads_artifact["version"],
                                "checksum": roads_artifact["checksum"]["value"],
                            },
                            "restrictions": {
                                "artifact_id": restrictions_artifact["artifact_id"],
                                "version": restrictions_artifact["version"],
                                "checksum": restrictions_artifact["checksum"]["value"],
                            },
                            "source": "OpenStreetMap",
                            "licence": roads_artifact.get("rights", {}).get("license_id"),
                            "attribution": roads_artifact.get("rights", {}).get("attribution"),
                            "retrieved_at": roads_metadata.get("retrieved_at"),
                            "source_timestamp": roads_metadata.get("source_timestamp"),
                            "area_of_interest_wgs84": roads_metadata.get("area_of_interest_wgs84"),
                        }
                    except FileNotFoundError:
                        self._json(404, {
                            "error": {"code": "network_artifact_not_found", "message": "A referenced OSM Artifact version does not exist."}
                        })
                        return
                    except (ArtifactIntegrityError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, AttributeError) as error:
                        self._json(422, {
                            "error": {"code": "network_artifact_rejected", "message": str(error)}
                        })
                        return
                if not isinstance(network, dict) or network.get("type") != "FeatureCollection":
                    self._json(400, {
                        "error": {"code": "invalid_network", "message": "network must be a GeoJSON FeatureCollection."}
                    })
                    return
                turn_restrictions = network.get("turn_restrictions", [])
                if not isinstance(turn_restrictions, list):
                    self._json(400, {
                        "error": {
                            "code": "invalid_turn_restrictions",
                            "message": "network.turn_restrictions must be a list.",
                        }
                    })
                    return
                try:
                    resolved_route = resolve_road_names(
                        request["parsed_route"], network, preserve_existing=True
                    )
                    result = reconstruct_gazette_route(resolved_route, network)
                    result["road_name_resolution"] = resolved_route.get(
                        "resolution_summary", {}
                    )
                    result["resolved_route_specification"] = resolved_route
                    source_restriction_count = (
                        network.get("metadata", {}).get("source_restriction_relation_count")
                        if artifact_lineage is not None and isinstance(network.get("metadata"), dict)
                        else None
                    )
                    unresolved_restriction_count = (
                        network.get("metadata", {}).get("unresolved_turn_restriction_count", 0)
                        if artifact_lineage is not None and isinstance(network.get("metadata"), dict)
                        else 0
                    )
                    result["turn_restriction_diagnostics"] = {
                        "restriction_records_supplied": "turn_restrictions" in network,
                        "restriction_record_count": len(turn_restrictions),
                        "source_relation_count": (
                            source_restriction_count
                            if source_restriction_count is not None
                            else len(turn_restrictions)
                        ),
                        "unresolved_source_relation_count": unresolved_restriction_count,
                        "status": (
                            "no_records_supplied"
                            if "turn_restrictions" not in network
                            else (
                                "evaluated_supplied_records" if turn_restrictions
                                else "source_relations_require_manual_review"
                                if source_restriction_count
                                else "empty_input_requires_source_completeness_review"
                            )
                        ),
                    }
                    if artifact_lineage is not None:
                        result["network_source_lineage"] = artifact_lineage
                        result["turn_restriction_diagnostics"]["source_artifact_ref"] = (
                            artifact_lineage["restrictions"]
                        )
                        result["review_requirements"] = list(result.get("review_requirements", [])) + [
                            "OSM restriction relation coverage is limited to the acquired bounding box; absence is not proof that no restriction exists.",
                            "Some source restriction relations could not be normalized into executable via-node rules and require manual review.",
                            "OSM road geometry and tags are source evidence, not proof of legal bus access or operational status.",
                            "Verify Gazette transcription, route topology, access restrictions and ODbL obligations before approval.",
                        ]
                    self._json(200, result)
                except GazetteGraphError as error:
                    self._json(400, {
                        "error": {"code": "invalid_gazette_graph", "message": str(error)}
                    })
                return
            if endpoint == "/v1/network/gazette/parse":
                allowed = {"source", "route", "outbound_text", "return_text", "network", "gazetteer"}
                required = {"source", "route", "outbound_text"}
                if (
                    not isinstance(request, dict)
                    or required - set(request)
                    or set(request) - allowed
                ):
                    self._json(400, {
                        "error": {
                            "code": "invalid_request",
                            "message": "Request needs source, route, outbound_text, and optional return_text, network and gazetteer.",
                        }
                    })
                    return
                try:
                    parsed = parse_gazette_route(
                        source=request["source"],
                        route=request["route"],
                        outbound_text=request["outbound_text"],
                        return_text=request.get("return_text"),
                    )
                    if "network" in request:
                        parsed = resolve_road_names(parsed, request["network"])
                    if "gazetteer" in request:
                        parsed = resolve_place_references(parsed, request["gazetteer"])
                    self._json(200, parsed)
                except GazetteRouteError as error:
                    self._json(400, {
                        "error": {"code": "invalid_gazette_route", "message": str(error)}
                    })
                return
            if endpoint == "/v1/network/designs/prepare":
                if not isinstance(request, dict) or set(request) - {
                    "network", "stops", "snap_tolerance_m"
                }:
                    self._json(400, {
                        "error": {
                            "code": "invalid_request",
                            "message": "Request must contain network, stops, and optional snap_tolerance_m.",
                        }
                    })
                    return
                try:
                    prepared = prepare_stop_graph(
                        request.get("network"),
                        request.get("stops"),
                        snap_tolerance_m=request.get("snap_tolerance_m", 100.0),
                    )
                    self._json(200, prepared)
                except NetworkImportError as error:
                    self._json(400, {
                        "error": {"code": "invalid_network", "message": str(error)}
                    })
                return
            if endpoint == "/v1/network/designs/preview":
                try:
                    self._json(200, design_candidate_corridors(request))
                except NetworkDesignError as error:
                    self._json(400, {"error": {"code": "invalid_design", "message": str(error)}})
                return
            allowed_route_fields = {"stops"} | _ALLOWED_PARAMETERS
            if endpoint == "/v1/network/routes/source-backed":
                allowed_route_fields.add("parsed_route")
            if not isinstance(request, dict) or set(request) - allowed_route_fields:
                self._json(
                    400,
                    {
                        "error": {
                            "code": "invalid_request",
                            "message": (
                                "Request must contain stops and only supported "
                                "network.route parameters; source-backed Gazette review "
                                "may additionally include parsed_route."
                            ),
                        }
                    },
                )
                return
            if "parsed_route" in request:
                if not isinstance(request["parsed_route"], dict):
                    self._json(400, {
                        "error": {
                            "code": "invalid_parsed_route",
                            "message": "parsed_route must be a parsed Gazette route object.",
                        }
                    })
                    return
                try:
                    build_direction_review_queues(request["parsed_route"])
                except (ValueError, TypeError, KeyError) as error:
                    self._json(400, {
                        "error": {
                            "code": "invalid_parsed_route",
                            "message": str(error),
                        }
                    })
                    return
            stops = request.get("stops")
            if not isinstance(stops, dict):
                self._json(
                    400,
                    {
                        "error": {
                            "code": "invalid_stops",
                            "message": "stops must be a GeoJSON FeatureCollection.",
                        }
                    },
                )
                return
            parameters = {
                key: value for key, value in request.items()
                if key in _ALLOWED_PARAMETERS
            }
            artifact_id = f"api.route-stops:{uuid.uuid4().hex}"
            try:
                source = foundry.store_artifact(
                    artifact_id=artifact_id,
                    version="1.0.0",
                    content=json.dumps(
                        stops, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                    ).encode("utf-8"),
                    created_by="trusted-application",
                    media_type=_ROUTE_MEDIA,
                    format_name="Foundry Spatial Feature Collection JSON",
                    spatial={"kind": "vector", "crs": _WGS84, "geometry_types": ["Point"]},
                )
                cell = _route_cell(source, parameters)
                capability = foundry.capabilities.get("network.route", "1.0.0")
                result = foundry.network_route_runner.execute(
                    cell=cell,
                    capability=capability,
                    actor_id="trusted-application",
                )
                run = result.run
                if run.get("status") != "succeeded":
                    error = run.get("error") or {}
                    status = 422 if error.get("code") == "output.validation_failed" else 502
                    self._json(status, {
                        "run_id": run.get("run_id"),
                        "status": run.get("status"),
                        "error": {
                            "code": error.get("code", "route_failed"),
                            "message": error.get("message", "Route calculation failed."),
                            "retryable": bool(error.get("retryable", False)),
                        },
                        "validation_report": result.validation_report,
                    })
                    return
                outputs = {item["output_port"]: item["artifact"] for item in run["outputs"]}
                route_ref = outputs["route"]
                route_artifact = foundry.get_artifact(
                    route_ref["artifact_id"], route_ref["version"]
                )
                legs_ref = outputs["legs"]
                legs_artifact = foundry.get_artifact(
                    legs_ref["artifact_id"], legs_ref["version"]
                )
                route = json.loads(foundry.read_artifact(route_artifact).decode("utf-8"))
                legs = json.loads(foundry.read_artifact(legs_artifact).decode("utf-8"))
                provenance = route_artifact.get("metadata", {}).get("provider_provenance", {})
                if endpoint == "/v1/network/routes/source-backed":
                    way_ids = provenance.get("osm_way_ids", [])
                    if not isinstance(way_ids, list) or not way_ids:
                        self._json(200, {
                            "run_id": run["run_id"],
                            "status": "route_succeeded_source_ids_unavailable",
                            "route": route,
                            "legs": legs,
                            "provenance": provenance,
                            "validation_report": result.validation_report,
                            "artifacts": outputs,
                            "source_acquisition": {
                                "status": "not_attempted",
                                "reason": "The routing provider returned no usable OSM way IDs.",
                            },
                        })
                        return
                    try:
                        extract = acquire_current_ways(
                            way_ids,
                            endpoint=overpass_endpoint,
                            timeout=30.0,
                            transport=osm_transport,
                        )
                        archived = osm_archive.persist(
                            extract, created_by="foundry-api-service"
                        )
                    except OpenStreetMapAcquisitionError:
                        self._json(502, {
                            "run_id": run["run_id"],
                            "status": "route_succeeded_source_acquisition_failed",
                            "route": route,
                            "legs": legs,
                            "provenance": provenance,
                            "validation_report": result.validation_report,
                            "artifacts": outputs,
                            "source_acquisition": {
                                "status": "failed",
                                "message": "Route calculation succeeded, but the bounded OSM acquisition failed; no source artifacts were archived.",
                            },
                        })
                        return
                    gazette_review = None
                    if "parsed_route" in request:
                        roads_artifact = foundry.get_artifact(
                            archived["roads"]["artifact_id"], archived["roads"]["version"]
                        )
                        network = json.loads(foundry.read_artifact(roads_artifact).decode("utf-8"))
                        resolved = resolve_road_names(request["parsed_route"], network)
                        queues = build_direction_review_queues(resolved)
                        stored_queues = []
                        for queue in queues:
                            queue_bytes = json.dumps(
                                queue, ensure_ascii=False, allow_nan=False, sort_keys=True,
                                separators=(",", ":"),
                            ).encode("utf-8")
                            queue_artifact = foundry.store_artifact(
                                artifact_id=f"gazette.review.{uuid.uuid4().hex}",
                                version="1.0.0",
                                content=queue_bytes,
                                created_by="foundry-api-service",
                                media_type="application/json",
                                format_name="Foundry Gazette Route Review Queue JSON",
                                rights=roads_artifact.get("rights"),
                                metadata={
                                    "artifact_role": "gazette_route_review_queue",
                                    "route_id": queue["route_id"],
                                    "direction": queue["direction"],
                                    "review_status": queue["status"],
                                    "source_roads_artifact": {
                                        "artifact_id": roads_artifact["artifact_id"],
                                        "version": roads_artifact["version"],
                                        "checksum": roads_artifact["checksum"]["value"],
                                    },
                                    "source_acquisition_id": roads_artifact.get("metadata", {}).get("acquisition_id"),
                                },
                            )
                            stored_queues.append({
                                "artifact": queue_artifact,
                                "readiness": route_review_readiness(queue),
                                "queue": queue,
                            })
                        gazette_review = {
                            "status": "review_queues_created",
                            "route_id": resolved["route"]["route_id"],
                            "road_name_resolution": resolved.get("resolution_summary", {}),
                            "directions": stored_queues,
                            "limitations": [
                                "Only directions supplied in parsed_route receive queues.",
                                "No road candidate is selected automatically.",
                                "Non-road instructions remain unresolved pending dedicated review.",
                                "Queue creation does not construct or approve route geometry.",
                            ],
                        }
                    self._json(201, {
                        "run_id": run["run_id"],
                        "status": "route_and_source_acquired",
                        "route": route,
                        "legs": legs,
                        "provenance": provenance,
                        "validation_report": result.validation_report,
                        "artifacts": outputs,
                        "source_acquisition": {
                            "status": "acquired_not_network_approved",
                            "acquisition": extract.acquisition,
                            "artifacts": {
                                key: {
                                    "artifact_id": archived[key]["artifact_id"],
                                    "version": archived[key]["version"],
                                    "checksum": archived[key]["checksum"],
                                }
                                for key in ("raw", "roads", "restrictions", "manifest")
                            },
                            "evidence": {
                                "source": {
                                    "record_id": archived["source_record"]["record_id"],
                                    "version": archived["source_record"]["version"],
                                },
                                "acquisition": {
                                    "record_id": archived["acquisition_record"]["record_id"],
                                    "version": archived["acquisition_record"]["version"],
                                },
                            },
                            "limitations": [
                                "The route geometry is an ORS candidate, not a Gazette-conforming or approved route.",
                                "Selected route way IDs, referencing restriction relations, and all way members in those returned relations were acquired; alternative roads remain outside this extract.",
                                "OSM does not establish legal bus access or operational status.",
                                "Missing requested ways and unresolved restriction relations remain unknown and require review.",
                            ],
                        },
                        "gazette_review": gazette_review,
                    })
                    return
                self._json(200, {
                    "run_id": run["run_id"],
                    "status": run["status"],
                    "route": route,
                    "legs": legs,
                    "provenance": provenance,
                    "validation_report": result.validation_report,
                    "artifacts": outputs,
                })
            except (ValueError, TypeError) as error:
                self._json(400, {"error": {"code": "invalid_request", "message": str(error)}})
            except Exception:
                # Do not expose provider credentials, internal paths, or stack traces.
                self._json(
                    500,
                    {
                        "error": {
                            "code": "internal_error",
                            "message": "Foundry could not complete the route request.",
                        }
                    },
                )

    return _BoundedHTTPServer((host, port), Handler, max_concurrency=max_concurrency)


def main() -> None:
    """Run the single-service-token API using environment-based secrets."""
    token = os.environ.get("FOUNDRY_API_TOKEN", "")
    provider_key = os.environ.get("OPENROUTESERVICE_API_KEY", "")
    if not token or not provider_key:
        raise SystemExit("FOUNDRY_API_TOKEN and OPENROUTESERVICE_API_KEY are required.")
    server = create_server(
        data_dir=Path(os.environ.get("FOUNDRY_DATA_DIR", "./foundry-data")),
        api_token=token,
        provider_api_key=provider_key,
        host=os.environ.get("FOUNDRY_API_HOST", "127.0.0.1"),
        port=int(os.environ.get("FOUNDRY_API_PORT", "8080")),
        max_concurrency=int(os.environ.get("FOUNDRY_API_MAX_CONCURRENCY", "4")),
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()