"""Run lifecycle integration for provider-backed network.route computations."""

from __future__ import annotations

import json
import math
import uuid
from copy import deepcopy
from typing import Any

from pyproj import CRS
from pyproj.exceptions import CRSError

from tessellatum_foundry.capabilities.network_route_errors import NetworkRouteProviderError
from tessellatum_foundry.execution.capabilities import CapabilityRegistryError
from tessellatum_foundry.execution.implementations import ImplementationRegistryError
from tessellatum_foundry.execution.protocol import NetworkRouteWorker
from tessellatum_foundry.execution.runs import RunRepository
from tessellatum_foundry.execution.service import (
    ExecutionPreconditionError,
    ExecutionResult,
    VectorBufferRunService,
)
from tessellatum_foundry.storage.artifacts import (
    ArtifactIntegrityError,
    FileSystemArtifactStore,
    utc_timestamp,
)
from tessellatum_foundry.validation.contracts import ContractRegistry
from tessellatum_foundry.validation.network_route import inspect_network_route_output
from tessellatum_foundry.validation.rights import build_rights_provenance_report

_ROUTE_MEDIA_TYPE = "application/vnd.tessellatum.spatial-feature-collection+json"
_LEGS_MEDIA_TYPE = "application/vnd.tessellatum.network-route-legs+json"
_WGS84 = CRS.from_epsg(4326)


class NetworkRouteRunService(VectorBufferRunService):
    """Execute a provider route and persist both output Artifacts and evidence."""

    def __init__(
        self,
        *,
        artifact_store: FileSystemArtifactStore,
        run_repository: RunRepository,
        worker: NetworkRouteWorker,
        contracts: ContractRegistry | None = None,
        implementations=None,
        capabilities=None,
    ) -> None:
        super().__init__(
            artifact_store=artifact_store,
            run_repository=run_repository,
            worker=worker,  # type: ignore[arg-type]
            contracts=contracts,
            implementations=implementations,
            capabilities=capabilities,
        )

    def execute(
        self,
        *,
        cell: dict[str, Any],
        capability: dict[str, Any],
        actor_id: str,
        retry_of_run_id: str | None = None,
        recipe_ref: dict[str, str] | None = None,
        recipe_execution_id: str | None = None,
        recipe_node_id: str | None = None,
        recipe_node_order: int | None = None,
        resolved_inputs: dict[str, dict[str, Any]] | None = None,
        pinned_runtime_image_digest: str | None = None,
    ) -> ExecutionResult:
        """Run one exact Cell version; provider-backed routes are never cached."""
        cell = deepcopy(cell)
        capability = deepcopy(capability)
        recipe_ref = deepcopy(recipe_ref)
        resolved_inputs = deepcopy(resolved_inputs or {})
        if pinned_runtime_image_digest is not None:
            raise ExecutionPreconditionError(
                "Network route providers do not use a container image digest."
            )
        self.contracts.validate("cell.schema.json", cell)
        self.contracts.validate("capability.schema.json", capability)
        try:
            capability = self.capabilities.require_exact(capability)
        except CapabilityRegistryError as error:
            raise ExecutionPreconditionError(str(error)) from error
        if capability.get("capability_id") != "network.route":
            raise ExecutionPreconditionError(
                "This Run service only supports network.route."
            )
        if (
            self.worker.capability_id != "network.route"
            or self.worker.capability_version != capability["version"]
        ):
            raise ExecutionPreconditionError(
                "Selected worker does not implement the exact supplied Capability version."
            )
        self.validate_worker_configuration()
        recipe_context = (
            recipe_ref,
            recipe_execution_id,
            recipe_node_id,
            recipe_node_order,
        )
        if any(value is None for value in recipe_context) and any(
            value is not None for value in recipe_context
        ):
            raise ExecutionPreconditionError(
                "Recipe reference, execution ID, node ID, and node order must be supplied together."
            )
        if recipe_node_order is not None and (
            not isinstance(recipe_node_order, int)
            or isinstance(recipe_node_order, bool)
            or recipe_node_order < 0
        ):
            raise ExecutionPreconditionError(
                "Recipe node order must be a non-negative integer."
            )
        if cell["capability"] != {
            "capability_id": "network.route",
            "version": capability["version"],
        }:
            raise ExecutionPreconditionError(
                "Geo-Cell capability reference does not match the supplied contract."
            )
        try:
            manifest = self.implementations.require_conformant(
                implementation_id=self.worker.implementation_id,
                version=self.worker.implementation_version,
                capability_id="network.route",
                capability_version=capability["version"],
            )
        except ImplementationRegistryError as error:
            raise ExecutionPreconditionError(str(error)) from error

        if set(cell.get("inputs", {})) != {"stops"}:
            raise ExecutionPreconditionError(
                "network.route Geo-Cells must bind exactly the declared stops input."
            )
        if set(cell.get("output_contracts", {})) != {"route", "legs"}:
            raise ExecutionPreconditionError(
                "network.route Geo-Cells must declare exactly route and legs outputs."
            )
        parameters = self._normalize_parameters(cell, capability)
        input_port = self._required_port(capability["input_ports"], "stops")
        route_port = self._required_port(capability["output_ports"], "route")
        legs_port = self._required_port(capability["output_ports"], "legs")
        route_contract = cell.get("output_contracts", {}).get("route")
        legs_contract = cell.get("output_contracts", {}).get("legs")
        if not isinstance(route_contract, dict) or not isinstance(legs_contract, dict):
            raise ExecutionPreconditionError(
                "Geo-Cell must declare route and legs output contracts."
            )
        route_media_type = self._output_media_type(route_contract, route_port)
        legs_media_type = self._output_media_type(legs_contract, legs_port)
        if (
            route_media_type != _ROUTE_MEDIA_TYPE
            or legs_media_type != _LEGS_MEDIA_TYPE
            or route_contract.get("data_kind") != route_port.get("data_kind")
            or legs_contract.get("data_kind") != legs_port.get("data_kind")
        ):
            raise ExecutionPreconditionError(
                "Route and leg output contracts must match network.route@1.0.0."
            )
        route_geometry_types = set(route_contract.get("geometry_types", [])).intersection(
            route_port.get("spatial", {}).get("geometry_types", [])
        )
        if not route_geometry_types:
            raise ExecutionPreconditionError(
                "Geo-Cell and network.route do not declare compatible route geometry types."
            )
        try:
            output_crs = self._resolve_crs(route_contract["crs"])
        except (CRSError, KeyError, TypeError, ValueError) as error:
            raise ExecutionPreconditionError(
                "Route output contract must declare a resolvable WGS84 CRS."
            ) from error
        if not output_crs.equals(_WGS84, ignore_axis_order=True):
            raise ExecutionPreconditionError(
                "network.route output must be declared in WGS84."
            )

        binding = cell.get("inputs", {}).get("stops")
        if not isinstance(binding, dict):
            raise ExecutionPreconditionError("Required stops input is not bound.")
        lineage: dict[str, str] = {}
        if binding.get("source") == "artifact":
            if resolved_inputs:
                raise ExecutionPreconditionError(
                    "Resolved upstream inputs were supplied for an Artifact-bound Cell."
                )
            artifact_ref = binding["artifact"]
        elif binding.get("source") == "cell_output":
            if recipe_ref is None or recipe_execution_id is None:
                raise ExecutionPreconditionError(
                    "A cell-output binding can only execute within a Recipe execution."
                )
            resolution = resolved_inputs.get("stops")
            if not isinstance(resolution, dict):
                raise ExecutionPreconditionError(
                    "The upstream cell-output binding has not been resolved."
                )
            source_run_id = resolution.get("source_run_id")
            source_output_port = resolution.get("source_output_port")
            artifact_ref = resolution.get("artifact")
            if (
                not isinstance(source_run_id, str)
                or not isinstance(source_output_port, str)
                or not isinstance(artifact_ref, dict)
            ):
                raise ExecutionPreconditionError(
                    "Resolved upstream input must identify its source Run, "
                    "output port, and Artifact."
                )
            source_run = self.run_repository.get_run(source_run_id)
            if (
                source_run["status"] != "succeeded"
                or source_run.get("recipe_execution_id") != recipe_execution_id
                or source_run.get("recipe") != recipe_ref
            ):
                raise ExecutionPreconditionError(
                    "Upstream Run must have succeeded within this exact Recipe execution."
                )
            if source_run["cell"] != {
                "cell_id": binding["cell_id"],
                "version": binding["cell_version"],
            }:
                raise ExecutionPreconditionError(
                    "Upstream Run does not belong to the exact Cell version in the binding."
                )
            if source_output_port != binding["output_port"]:
                raise ExecutionPreconditionError(
                    "Resolved upstream output port differs from the Cell binding."
                )
            if not any(
                item.get("output_port") == source_output_port
                and item.get("artifact") == artifact_ref
                for item in source_run.get("outputs", [])
            ):
                raise ExecutionPreconditionError(
                    "Upstream Run did not produce the resolved Artifact on that output port."
                )
            lineage = {
                "source_run_id": source_run_id,
                "source_output_port": source_output_port,
            }
        else:
            raise ExecutionPreconditionError("Unsupported stops input binding source.")
        if set(resolved_inputs) - {"stops"}:
            raise ExecutionPreconditionError(
                "Resolved inputs contain ports not declared by network.route."
            )
        try:
            input_artifact = self.artifact_store.get_artifact(
                artifact_ref["artifact_id"], artifact_ref["version"]
            )
        except FileNotFoundError as error:
            raise ExecutionPreconditionError(
                "Resolved stops Artifact is not registered."
            ) from error
        if input_artifact["media_type"] not in input_port.get("accepted_media_types", []):
            raise ExecutionPreconditionError(
                "Stops Artifact media type is not accepted by network.route."
            )
        if input_artifact.get("spatial", {}).get("kind") != "vector":
            raise ExecutionPreconditionError("Stops Artifact must contain vector data.")
        input_crs_declaration = input_artifact.get("spatial", {}).get("crs")
        if not input_crs_declaration:
            raise ExecutionPreconditionError("Stops Artifact must declare its CRS.")
        try:
            input_crs = self._resolve_crs(input_crs_declaration)
        except (CRSError, TypeError, ValueError) as error:
            raise ExecutionPreconditionError("Stops Artifact CRS is invalid.") from error
        if not input_crs.equals(_WGS84, ignore_axis_order=True):
            raise ExecutionPreconditionError(
                "network.route v1 accepts WGS84 longitude/latitude stop coordinates only."
            )
        try:
            input_bytes = self.artifact_store.read_bytes(input_artifact)
        except ArtifactIntegrityError as error:
            raise ExecutionPreconditionError(
                f"Stops Artifact failed checksum verification: {error}"
            ) from error
        try:
            input_stops = json.loads(input_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ExecutionPreconditionError(
                "Stops Artifact must contain valid UTF-8 GeoJSON."
            ) from error
        self._validate_stops(input_stops)
        if input_artifact.get("spatial", {}).get("geometry_types") != ["Point"]:
            raise ExecutionPreconditionError(
                "Stops Artifact geometry_types metadata must be exactly ['Point']."
            )
        self._validate_spatial_declarations(
            cell=cell,
            capability=capability,
            resolved_artifacts={"stops": input_artifact},
        )

        input_snapshot = {
            "input_port": "stops",
            "artifact": {
                "artifact_id": input_artifact["artifact_id"],
                "version": input_artifact["version"],
            },
            "checksum": input_artifact["checksum"]["value"],
            **lineage,
        }
        attempt = 1
        if retry_of_run_id is not None:
            previous = self.run_repository.get_run(retry_of_run_id)
            if (
                previous["status"] not in {"failed", "timed_out"}
                or not previous.get("error", {}).get("retryable", False)
            ):
                raise ExecutionPreconditionError(
                    "Only retryable failed or timed-out Runs can be retried."
                )
            if (
                previous["cell"] != {"cell_id": cell["cell_id"], "version": cell["version"]}
                or previous["capability"] != {
                    "capability_id": "network.route",
                    "version": capability["version"],
                }
                or previous.get("input_snapshots") != [input_snapshot]
                or previous.get("normalized_parameters") != parameters
                or previous.get("recipe") != recipe_ref
                or previous.get("recipe_execution_id") != recipe_execution_id
                or previous.get("recipe_node_id") != recipe_node_id
                or previous.get("recipe_node_order") != recipe_node_order
            ):
                raise ExecutionPreconditionError(
                    "A retry must preserve the exact Cell, Capability, inputs, "
                    "parameters and Recipe context."
                )
            attempt = previous["attempt"] + 1

        run_id = f"run:{uuid.uuid4().hex}"
        self.run_repository.create_queued_run(
            run_id=run_id,
            cell={"cell_id": cell["cell_id"], "version": cell["version"]},
            capability={"capability_id": "network.route", "version": capability["version"]},
            input_snapshots=[input_snapshot],
            normalized_parameters=parameters,
            attempt=attempt,
            retry_of_run_id=retry_of_run_id,
            recipe=recipe_ref,
            recipe_execution_id=recipe_execution_id,
            recipe_node_id=recipe_node_id,
            recipe_node_order=recipe_node_order,
        )
        manifest_checksum = self.implementations.manifest_checksum(
            manifest["implementation_id"], manifest["version"]
        )
        self.run_repository.transition(
            run_id,
            expected_status="queued",
            new_status="running",
            fields={
                "started_at": utc_timestamp(),
                "worker": {
                    "worker_id": self.worker.worker_id,
                    "worker_type": self.worker.worker_type,
                },
                "implementation": {
                    "implementation_id": manifest["implementation_id"],
                    "version": manifest["version"],
                    "manifest_checksum": manifest_checksum,
                },
            },
            event_type="worker_started",
            event_detail={
                "provider_id": getattr(self.worker, "provider_id", "unknown"),
                "implementation_id": manifest["implementation_id"],
            },
        )

        try:
            result = self.worker.execute(
                input_bytes=input_bytes,
                capability_version=capability["version"],
                parameters=parameters,
                request_id=run_id,
            )
        except NetworkRouteProviderError as error:
            failed = self.run_repository.transition(
                run_id,
                expected_status="running",
                new_status="failed",
                fields={
                    "finished_at": utc_timestamp(),
                    "error": {
                        "code": f"network_route.{error.code}",
                        "message": str(error),
                        "retryable": error.retryable,
                    },
                },
                event_type="provider_failed",
                event_detail={"provider_error_code": error.code},
            )
            return ExecutionResult(failed, None, None)
        except Exception as error:
            failed = self.run_repository.transition(
                run_id,
                expected_status="running",
                new_status="failed",
                fields={
                    "finished_at": utc_timestamp(),
                    "error": {
                        "code": "network_route.internal_error",
                        "message": f"{type(error).__name__}: {error}",
                        "retryable": False,
                    },
                },
                event_type="execution_failed",
            )
            return ExecutionResult(failed, None, None)

        inspection = inspect_network_route_output(
            input_stops=input_stops,
            route_feature_collection=result.route_feature_collection,
            legs_collection=result.legs_collection,
            expected_crs=route_contract["crs"],
            actual_crs={"authority": "EPSG", "code": 4326},
            round_trip=parameters.get("round_trip", False),
            max_route_distance_m=parameters.get("max_route_distance_m"),
            max_route_duration_s=parameters.get("max_route_duration_s"),
        )
        output_report = self._network_route_report(run_id, inspection)
        self.run_repository.save_validation_report(output_report)
        if not inspection.passed:
            failed = self.run_repository.transition(
                run_id,
                expected_status="running",
                new_status="failed",
                fields={
                    "finished_at": utc_timestamp(),
                    "validation_report_ids": [output_report["report_id"]],
                    "error": {
                        "code": "output.validation_failed",
                        "message": "Route outputs did not satisfy network.route@1.0.0.",
                        "retryable": False,
                    },
                },
                event_type="output_validation_failed",
            )
            return ExecutionResult(failed, None, output_report)

        provider_provenance = deepcopy(result.provenance)
        rights_provenance = {
            "source_artifact": {
                "artifact_id": input_artifact["artifact_id"],
                "version": input_artifact["version"],
            },
            "declaration_status": (
                "declared_unverified"
                if input_artifact.get("rights") is not None
                else "unknown"
            ),
        }
        route_bytes = json.dumps(
            result.route_feature_collection,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        legs_bytes = json.dumps(
            result.legs_collection,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        shared_metadata = {
            "producer_run_id": run_id,
            "provider_provenance": provider_provenance,
            "rights_provenance": rights_provenance,
        }
        route_artifact = self.artifact_store.put_bytes(
            artifact_id=f"artifact:{run_id}:route",
            version="1.0.0",
            content=route_bytes,
            created_by=actor_id,
            media_type=route_media_type,
            format_name="Foundry Network Route GeoJSON",
            spatial={
                "kind": "vector",
                "crs": route_contract["crs"],
                "geometry_types": list(inspection.geometry_types),
            },
            rights=input_artifact.get("rights"),
            metadata={
                **shared_metadata,
                "output_port": "route",
                "total_distance_m": inspection.total_distance_m,
                "total_duration_s": inspection.total_duration_s,
            },
        )
        legs_artifact = self.artifact_store.put_bytes(
            artifact_id=f"artifact:{run_id}:legs",
            version="1.0.0",
            content=legs_bytes,
            created_by=actor_id,
            media_type=legs_media_type,
            format_name="Foundry Network Route Leg Collection JSON",
            rights=input_artifact.get("rights"),
            metadata={**shared_metadata, "output_port": "legs"},
        )
        route_rights_report = build_rights_provenance_report(
            run_id=run_id,
            input_artifact=input_artifact,
            output_artifact=route_artifact,
        )
        legs_rights_report = build_rights_provenance_report(
            run_id=run_id,
            input_artifact=input_artifact,
            output_artifact=legs_artifact,
        )
        legs_rights_report["report_id"] = f"report:{run_id}:legs:rights"
        rights_reports = [route_rights_report, legs_rights_report]
        for report in rights_reports:
            self.run_repository.save_validation_report(report)
        finished = self.run_repository.transition(
            run_id,
            expected_status="running",
            new_status="succeeded",
            fields={
                "finished_at": utc_timestamp(),
                "outputs": [
                    {
                        "output_port": "route",
                        "artifact": {
                            "artifact_id": route_artifact["artifact_id"],
                            "version": route_artifact["version"],
                        },
                    },
                    {
                        "output_port": "legs",
                        "artifact": {
                            "artifact_id": legs_artifact["artifact_id"],
                            "version": legs_artifact["version"],
                        },
                    },
                ],
                "validation_report_ids": [
                    output_report["report_id"],
                    *[report["report_id"] for report in rights_reports],
                ],
                "resource_usage": {"duration_ms": result.duration_ms},
            },
            event_type="run_succeeded",
            event_detail={"provider_provenance": provider_provenance},
        )
        return ExecutionResult(finished, route_artifact, output_report)

    @staticmethod
    def _finite_number(value: Any) -> bool:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
        try:
            return math.isfinite(value)
        except OverflowError:
            return False

    @staticmethod
    def _resolve_crs(value: Any) -> CRS:
        if not isinstance(value, dict):
            raise ValueError("CRS declaration must be an object.")
        if "authority" in value and "code" in value:
            return CRS.from_authority(str(value["authority"]), str(value["code"]))
        if "wkt2" in value:
            return CRS.from_wkt(value["wkt2"])
        raise ValueError("CRS declaration must contain authority/code or WKT2.")

    @staticmethod
    def _validate_stops(input_stops: Any) -> None:
        if (
            not isinstance(input_stops, dict)
            or input_stops.get("type") != "FeatureCollection"
            or not isinstance(input_stops.get("features"), list)
            or not 2 <= len(input_stops["features"]) <= 50
        ):
            raise ExecutionPreconditionError(
                "Stops input must be a FeatureCollection containing 2–50 Point features."
            )
        identifiers: list[str] = []
        for index, feature in enumerate(input_stops["features"]):
            if (
                not isinstance(feature, dict)
                or not isinstance(feature.get("id"), str)
                or not feature["id"].strip()
            ):
                raise ExecutionPreconditionError(
                    f"Stop {index} requires a non-empty stable string id."
                )
            geometry = feature.get("geometry")
            coordinates = (
                geometry.get("coordinates") if isinstance(geometry, dict) else None
            )
            if (
                not isinstance(geometry, dict)
                or geometry.get("type") != "Point"
                or not isinstance(coordinates, (list, tuple))
                or len(coordinates) != 2
                or any(not NetworkRouteRunService._finite_number(value) for value in coordinates)
                or not -180 <= coordinates[0] <= 180
                or not -90 <= coordinates[1] <= 90
            ):
                raise ExecutionPreconditionError(
                    f"Stop {index} must be a finite 2D WGS84 Point."
                )
            identifiers.append(feature["id"])
        if len(set(identifiers)) != len(identifiers):
            raise ExecutionPreconditionError("Stop identifiers must be unique.")

    @staticmethod
    def _network_route_report(run_id: str, inspection: Any) -> dict[str, Any]:
        findings = [
            {
                "code": finding.code,
                "severity": finding.severity,
                "status": finding.status,
                "message": finding.message,
                "json_pointer": finding.json_pointer,
            }
            for finding in inspection.findings
        ]
        passed = inspection.passed
        return {
            "report_id": f"report:{run_id}:network-route-output",
            "subject": {"kind": "run", "id": run_id},
            "stage": "execution_output",
            "overall_status": "passed" if passed else "failed",
            "created_at": utc_timestamp(),
            "validator": {
                "name": "foundry-network-route-critic",
                "version": "0.1.0",
            },
            "findings": findings,
            "summary": (
                "Route geometry, ordered legs and supplied hard constraints passed."
                if passed
                else "One or more network route output checks failed."
            ),
            "assessed_dimensions": [
                "route_geometry",
                "ordered_stop_occurrence",
                "multiline_continuity",
                "ordered_stop_legs",
                "distance_duration_metrics",
                "stop_endpoint_alignment",
                "hard_route_constraints",
                "declared_crs",
            ],
            "unassessed_dimensions": [
                "provider_network_coverage",
                "legal_access_and_restrictions",
                "traffic_reliability",
                "provider_source_data_quality",
                "methodological_suitability",
                "licence_permission",
            ],
        }
