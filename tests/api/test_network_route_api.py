from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request

from tessellatum_foundry.api.network_route import create_server
from tessellatum_foundry.execution.protocol import NetworkRouteWorkerResult, WorkerResult
from tessellatum_foundry.capabilities.vector_buffer import buffer_feature_collection
from tessellatum_foundry.capabilities.vector_reproject import reproject_feature_collection

TOKEN = "test-service-token-that-is-at-least-32-chars"
STOPS = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "id": "origin",
            "geometry": {"type": "Point", "coordinates": [36.8, -1.3]},
            "properties": {},
        },
        {
            "type": "Feature",
            "id": "destination",
            "geometry": {"type": "Point", "coordinates": [36.9, -1.2]},
            "properties": {},
        },
    ],
}


class FakeRouteWorker:
    capability_id = "network.route"
    capability_version = "1.0.0"
    implementation_id = "network-route-openrouteservice"
    implementation_version = "1.0.0"
    worker_id = "test-route-provider"
    worker_type = "remote"
    provider_id = "openrouteservice"

    def execute(self, *, input_bytes, capability_version, parameters, request_id):
        stops = json.loads(input_bytes)
        coordinates = [feature["geometry"]["coordinates"] for feature in stops["features"]]
        if parameters.get("round_trip"):
            coordinates.append(coordinates[0])
        legs = []
        for index in range(len(coordinates) - 1):
            legs.append({
                "sequence": index,
                "from_stop_id": stops["features"][index % len(stops["features"])]["id"],
                "to_stop_id": stops["features"][(index + 1) % len(stops["features"])]["id"],
                "distance_m": 1000.0,
                "duration_s": 120.0,
            })
        return NetworkRouteWorkerResult(
            route_feature_collection={
                "type": "FeatureCollection",
                "features": [{
                    "type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": coordinates},
                    "properties": {},
                }],
            },
            legs_collection={"type": "NetworkRouteLegCollection", "legs": legs},
            provenance={
                "provider_id": "openrouteservice",
                "provider_profile": "driving-car",
                "foundry_run_id": request_id,
                "provider_response_request_id": "test-provider-response",
                "osm_way_ids": [100, 200],
                "osm_way_id_count": 2,
            },
            duration_ms=5,
        )




class FakeBufferWorker:
    capability_id = "vector.buffer"
    capability_version = "1.0.0"
    implementation_id = "vector-buffer-shapely"
    implementation_version = "1.0.0"
    worker_id = "test-buffer-worker"
    worker_type = "local_docker"

    def image_digest(self):
        return "sha256:" + "a" * 64

    def execute(self, *, input_bytes, capability_version, input_crs, measurement_crs, parameters, runtime_image_digest=None):
        output = buffer_feature_collection(
            json.loads(input_bytes),
            input_crs=input_crs,
            measurement_crs=measurement_crs,
            **parameters,
        )
        authority, code = output.crs.to_authority()
        return WorkerResult(
            feature_collection=output.feature_collection,
            crs={"authority": authority, "code": int(code) if code.isdigit() else code},
            duration_ms=1,
            runtime_image_digest=runtime_image_digest or self.image_digest(),
        )



class FakeReprojectWorker:
    capability_id = "vector.reproject"
    capability_version = "1.0.0"
    implementation_id = "vector-reproject-pyproj-shapely"
    implementation_version = "1.0.0"
    worker_id = "test-reproject-worker"
    worker_type = "local_docker"

    def image_digest(self):
        return "sha256:" + "b" * 64

    def execute(self, *, input_bytes, capability_version, input_crs, target_crs, parameters, runtime_image_digest=None):
        output = reproject_feature_collection(
            json.loads(input_bytes), input_crs=input_crs, target_crs=target_crs
        )
        return WorkerResult(
            feature_collection=output.feature_collection,
            crs=target_crs,
            duration_ms=1,
            runtime_image_digest=runtime_image_digest or self.image_digest(),
            coordinate_operation=output.coordinate_operation,
        )


def start_server(tmp_path, *, osm_transport=None):
    server = create_server(
        data_dir=tmp_path / "data",
        api_token=TOKEN,
        provider_api_key="unused-in-test",
        host="127.0.0.1",
        port=0,
        network_route_worker=FakeRouteWorker(),
        vector_buffer_worker=FakeBufferWorker(),
        vector_reproject_worker=FakeReprojectWorker(),
        osm_transport=osm_transport,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_address[1]}"


def post(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/routes",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def post_source_backed_route(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/routes/source-backed",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_source_backed_route_chains_through_gazette_review_and_validation(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    calls = []

    def transport(endpoint, payload, timeout, user_agent):
        from urllib.parse import parse_qs
        calls.append(parse_qs(payload.decode("utf-8"))["data"][0])
        return _osm_overpass_response()

    parsed_route = parse_gazette_route(
        source={
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        route={
            "route_id": "GN16879-SOURCE-BACKED",
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        outbound_text="Example Road",
    )
    server, thread, base_url = start_server(tmp_path, osm_transport=transport)
    try:
        status, result = post_source_backed_route(
            base_url,
            {"stops": STOPS, "travel_profile": "car", "parsed_route": parsed_route},
        )
        assert status == 201, result
        queue_entry = result["gazette_review"]["directions"][0]
        queue_artifact = queue_entry["artifact"]
        assert queue_artifact["metadata"]["artifact_role"] == "gazette_route_review_queue"
        assert queue_entry["queue"]["instructions"][0]["candidates"][0]["source_id"] == "way/100"
        assert queue_entry["readiness"]["ready_for_network_reconstruction"] is False

        decision_status, decision = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/decisions",
            {
                "queue_artifact": {
                    "artifact_id": queue_artifact["artifact_id"],
                    "version": queue_artifact["version"],
                },
                "instruction_id": queue_entry["queue"]["instructions"][0]["instruction_id"],
                "source_id": "way/100",
                "decision": "select",
                "reviewer": "trusted-test-reviewer",
                "reviewed_at": "2026-12-12T12:00:00Z",
                "rationale": "Exact road-name candidate checked against the immutable OSM road source.",
            },
        )
        assert decision_status == 201, decision

        artifacts = result["source_acquisition"]["artifacts"]
        reconstruction_status, reconstruction = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/reconstruct",
            {
                "queue_artifact": {
                    "artifact_id": decision["artifact"]["artifact_id"],
                    "version": decision["artifact"]["version"],
                },
                "network_artifacts": {
                    "roads": {
                        "artifact_id": artifacts["roads"]["artifact_id"],
                        "version": artifacts["roads"]["version"],
                    },
                    "restrictions": {
                        "artifact_id": artifacts["restrictions"]["artifact_id"],
                        "version": artifacts["restrictions"]["version"],
                    },
                },
            },
        )
        assert reconstruction_status == 200, reconstruction
        candidate_ref = reconstruction["candidate_geometry_artifact"]
        validation_status, validation = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/validate",
            {"candidate_artifact": {
                "artifact_id": candidate_ref["artifact_id"],
                "version": candidate_ref["version"],
            }},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201, result
    assert result["status"] == "route_and_source_acquired"
    assert result["provenance"]["osm_way_ids"] == [100, 200]
    assert len(calls) == 1
    assert "way(id:100,200)" in calls[0]
    assert "way(r.restrictions)" in calls[0]
    assert result["source_acquisition"]["acquisition"]["requested_osm_way_ids"] == [100, 200]
    assert result["source_acquisition"]["acquisition"]["missing_osm_way_ids"] == [200]
    assert set(result["source_acquisition"]["artifacts"]) == {
        "raw", "roads", "restrictions", "manifest"
    }
    assert result["source_acquisition"]["status"] == "acquired_not_network_approved"
    assert any("not a Gazette-conforming" in item for item in result["source_acquisition"]["limitations"])
    assert decision_status == 201
    assert reconstruction["status"] == "candidate_needs_review"
    assert validation_status == 200, validation
    assert validation["validation"]["status"] == "passed_structural_source_checks"
    assert validation["validation_report_artifact"]["metadata"]["route_approval_status"] == "not_approved"


def test_source_backed_route_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_source_backed_route(
            base_url, {"stops": STOPS}, token="invalid"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_route_api_returns_run_artifacts_and_provider_provenance(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post(base_url, {"stops": STOPS, "travel_profile": "car"})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "succeeded"
    assert result["run_id"].startswith("run:")
    assert result["route"]["type"] == "FeatureCollection"
    assert result["legs"]["legs"][0]["from_stop_id"] == "origin"
    assert result["provenance"]["provider_id"] == "openrouteservice"
    assert result["validation_report"]["overall_status"] == "passed"
    assert set(result["artifacts"]) == {"route", "legs"}


def test_route_api_rejects_missing_service_token(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post(base_url, {"stops": STOPS}, token="wrong-token")