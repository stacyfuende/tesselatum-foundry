from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tessellatum_foundry.execution.network_route_service import NetworkRouteRunService
from tessellatum_foundry.execution.service import ExecutionPreconditionError
from tessellatum_foundry.execution.recipes import RecipeExecutionService
from tessellatum_foundry.execution.protocol import NetworkRouteWorkerResult
from tessellatum_foundry.execution.runs import RunRepository
from tessellatum_foundry.storage.artifacts import FileSystemArtifactStore


ROUTE_MEDIA = "application/vnd.tessellatum.spatial-feature-collection+json"
LEGS_MEDIA = "application/vnd.tessellatum.network-route-legs+json"
WGS84 = {"authority": "EPSG", "code": 4326}


class FakeNetworkRouteWorker:
    capability_id = "network.route"
    capability_version = "1.0.0"
    implementation_id = "network-route-openrouteservice"
    implementation_version = "1.0.0"
    worker_id = "test-openrouteservice"
    worker_type = "remote"
    provider_id = "openrouteservice"

    def __init__(self, *, bad_endpoint: bool = False, fail: bool = False):
        self.bad_endpoint = bad_endpoint
        self.fail = fail
        self.calls = 0

    def execute(
        self,
        *,
        input_bytes: bytes,
        capability_version: str,
        parameters: dict[str, Any],
        request_id: str,
    ) -> NetworkRouteWorkerResult:
        self.calls += 1
        from tessellatum_foundry.capabilities.network_route import NetworkRouteProviderError

        if self.fail:
            raise NetworkRouteProviderError(
                "provider_timeout", "Provider timed out.", retryable=True
            )
        stops = json.loads(input_bytes)
        coords = [
            feature["geometry"]["coordinates"] for feature in stops["features"]
        ]
        if self.bad_endpoint:
            coords[0] = [0, 0]
        legs = []
        for index in range(len(stops["features"]) - 1):
            legs.append({
                "sequence": index,
                "from_stop_id": stops["features"][index]["id"],
                "to_stop_id": stops["features"][index + 1]["id"],
                "distance_m": 12000.0,
                "duration_s": 900.0,
            })
        return NetworkRouteWorkerResult(
            route_feature_collection={
                "type": "FeatureCollection",
                "features": [{
                    "type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": coords},
                    "properties": {},
                }],
            },
            legs_collection={"type": "NetworkRouteLegCollection", "legs": legs},
            provenance={
                "provider_id": "openrouteservice",
                "provider_profile": "driving-car",
                "provider_request_id": request_id,
                "provider_response_request_id": "ors-test-123",
            },
            duration_ms=12,
        )


def make_source(store: FileSystemArtifactStore):
    stops = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "stop-a",
                "geometry": {"type": "Point", "coordinates": [36.8, -1.3]},
                "properties": {"name": "A"},
            },
            {
                "type": "Feature",
                "id": "stop-b",
                "geometry": {"type": "Point", "coordinates": [36.9, -1.2]},
                "properties": {"name": "B"},
            },
            {
                "type": "Feature",
                "id": "stop-c",
                "geometry": {"type": "Point", "coordinates": [37.0, -1.1]},
                "properties": {"name": "C"},
            },
        ],
    }
    return store.put_bytes(
        artifact_id="source.route-stops",
        version="1.0.0",
        content=json.dumps(stops, allow_nan=False).encode("utf-8"),
        created_by="route-test",
        media_type=ROUTE_MEDIA,
        format_name="Foundry Spatial Feature Collection JSON",
        spatial={"kind": "vector", "crs": WGS84, "geometry_types": ["Point"]},
    )


def make_cell(artifact):
    return {
        "cell_id": "route-between-stops",
        "version": "1.0.0",
        "capability": {"capability_id": "network.route", "version": "1.0.0"},
        "inputs": {
            "stops": {
                "source": "artifact",
                "artifact": {
                    "artifact_id": artifact["artifact_id"],
                    "version": artifact["version"],
                },
            }
        },
        "parameters": {"travel_profile": "car", "objective": "fastest"},
        "output_contracts": {
            "route": {
                "data_kind": "vector",
                "media_types": [ROUTE_MEDIA],
                "crs": WGS84,
                "geometry_types": ["LineString", "MultiLineString"],
            },
            "legs": {
                "data_kind": "table",
                "media_types": [LEGS_MEDIA],
            },
        },
    }


def make_service(tmp_path: Path, worker):
    store = FileSystemArtifactStore(tmp_path / "artifacts")
    runs = RunRepository(tmp_path / "control")
    service = NetworkRouteRunService(
        artifact_store=store,
        run_repository=runs,
        worker=worker,
    )
    return store, runs, service


def test_network_route_run_persists_both_outputs_and_provider_provenance(tmp_path):
    worker = FakeNetworkRouteWorker()
    store, runs, service = make_service(tmp_path, worker)
    source = make_source(store)
    capability = service.capabilities.get("network.route", "1.0.0")

    result = service.execute(
        cell=make_cell(source),
        capability=capability,
        actor_id="route-test",
    )

    assert result.run["status"] == "succeeded", result.run.get("error")
    assert result.run["worker"]["worker_type"] == "remote"
    assert result.run["implementation"]["implementation_id"] == (
        "network-route-openrouteservice"
    )
    assert result.run.get("runtime_image_digest") is None
    assert {item["output_port"] for item in result.run["outputs"]} == {
        "route",
        "legs",
    }
    assert result.validation_report["overall_status"] == "passed"
    assert len(result.run["validation_report_ids"]) == 3
    assert len(set(result.run["validation_report_ids"])) == 3
    assert result.output_artifact["media_type"] == ROUTE_MEDIA
    assert result.output_artifact["metadata"]["provider_provenance"]["provider_id"] == (
        "openrouteservice"
    )
    leg_output = next(item for item in result.run["outputs"] if item["output_port"] == "legs")
    legs_artifact = store.get_artifact(
        leg_output["artifact"]["artifact_id"], leg_output["artifact"]["version"]
    )
    legs = json.loads(store.read_bytes(legs_artifact))
    assert legs["legs"][1]["from_stop_id"] == "stop-b"
    assert runs.get_run(result.run["run_id"])["status"] == "succeeded"


def test_network_route_run_rejects_bad_endpoint_without_persisting_artifacts(tmp_path):
    worker = FakeNetworkRouteWorker(bad_endpoint=True)
    store, _, service = make_service(tmp_path, worker)
    source = make_source(store)

    result = service.execute(
        cell=make_cell(source),
        capability=service.capabilities.get("network.route", "1.0.0"),
        actor_id="route-test",
    )

    assert result.run["status"] == "failed"
    assert result.run["error"]["code"] == "output.validation_failed"
    assert result.output_artifact is None
    assert result.validation_report["overall_status"] == "failed"


def test_network_route_run_records_retryable_provider_failure(tmp_path):
    worker = FakeNetworkRouteWorker(fail=True)
    store, _, service = make_service(tmp_path, worker)
    source = make_source(store)

    result = service.execute(
        cell=make_cell(source),
        capability=service.capabilities.get("network.route", "1.0.0"),
        actor_id="route-test",
    )

    assert result.run["status"] == "failed"
    assert result.run["error"]["code"] == "network_route.provider_timeout"
    assert result.run["error"]["retryable"] is True
    assert result.output_artifact is None


def test_network_route_run_rejects_projected_stop_artifact_before_provider_call(tmp_path):
    worker = FakeNetworkRouteWorker()
    store, _, service = make_service(tmp_path, worker)
    source = make_source(store)
    source["spatial"]["crs"] = {"authority": "EPSG", "code": 32737}

    # Re-registering a changed record is intentionally impossible; use a fresh artifact.
    projected = store.put_bytes(
        artifact_id="source.projected-stops",
        version="1.0.0",
        content=store.read_bytes(make_source(store)),
        created_by="route-test",
        media_type=ROUTE_MEDIA,
        format_name="Foundry Spatial Feature Collection JSON",
        spatial={
            "kind": "vector",
            "crs": {"authority": "EPSG", "code": 32737},
            "geometry_types": ["Point"],
        },
    )
    cell = make_cell(projected)
    import pytest
    from tessellatum_foundry.execution.service import ExecutionPreconditionError

    with pytest.raises(ExecutionPreconditionError, match="WGS84"):
        service.execute(
            cell=cell,
            capability=service.capabilities.get("network.route", "1.0.0"),
            actor_id="route-test",
        )
    assert worker.calls == 0



def test_network_route_runner_participates_in_recipe_and_exposes_both_ports(tmp_path):
    worker = FakeNetworkRouteWorker()
    store, _, service = make_service(tmp_path, worker)
    source = make_source(store)
    cell = make_cell(source)
    capability = service.capabilities.get("network.route", "1.0.0")
    recipe = {
        "recipe_id": "route-and-leg-products",
        "version": "1.0.0",
        "title": "Calculate route and leg metrics",
        "nodes": [{
            "node_id": "route",
            "cell": {"cell_id": cell["cell_id"], "version": cell["version"]},
        }],
        "edges": [],
        "declared_outputs": [
            {"name": "route_geometry", "node_id": "route", "output_port": "route"},
            {"name": "leg_metrics", "node_id": "route", "output_port": "legs"},
        ],
    }
    recipes = RecipeExecutionService(
        cell_runners={("network.route", "1.0.0"): service},
        artifact_store=store,
    )

    result = recipes.execute(
        recipe=recipe,
        cells={(cell["cell_id"], cell["version"]): cell},
        capabilities={(capability["capability_id"], capability["version"]): capability},
        actor_id="route-test",
    )

    assert result.status == "succeeded"
    assert set(result.outputs) == {"route_geometry", "leg_metrics"}
    run = result.node_results["route"].run
    assert run["recipe_execution_id"] == result.execution_id
    assert {item["output_port"] for item in run["outputs"]} == {"route", "legs"}



def test_network_route_run_rejects_arbitrarily_large_stop_coordinate_before_provider_call(tmp_path):
    worker = FakeNetworkRouteWorker()
    store, _, service = make_service(tmp_path, worker)
    source = make_source(store)
    stops = json.loads(store.read_bytes(source))
    stops["features"][0]["geometry"]["coordinates"][0] = 10**10000
    invalid = store.put_bytes(
        artifact_id="source.oversized-coordinate",
        version="1.0.0",
        content=json.dumps(stops).encode("utf-8"),
        created_by="route-test",
        media_type=ROUTE_MEDIA,
        format_name="Foundry Spatial Feature Collection JSON",
        spatial={"kind": "vector", "crs": WGS84, "geometry_types": ["Point"]},
    )
    import pytest

    with pytest.raises(ExecutionPreconditionError):
        service.execute(
            cell=make_cell(invalid),
            capability=service.capabilities.get("network.route", "1.0.0"),
            actor_id="route-test",
        )
    assert worker.calls == 0
