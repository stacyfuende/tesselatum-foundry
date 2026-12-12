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
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_route_api_rejects_unknown_request_parameters(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post(base_url, {"stops": STOPS, "provider": "choose-me"})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 400
    assert result["error"]["code"] == "invalid_request"


def test_route_api_rejects_oversized_body_before_reading_it(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        request = urllib.request.Request(
            f"{base_url}/v1/network/routes",
            data=b"x",
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
                "Content-Length": str(2 * 1024 * 1024 + 1),
            },
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=5)
            raise AssertionError("Expected oversized request to be rejected.")
        except urllib.error.HTTPError as error:
            assert error.code == 413
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_route_api_health_check_does_not_require_provider_request(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        with urllib.request.urlopen(f"{base_url}/healthz", timeout=5) as response:
            payload = json.loads(response.read())
            assert response.status == 200
            assert payload["status"] == "ok"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def post_design(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/designs/preview",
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


def test_design_preview_assembles_candidate_corridor_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "stops": [{"stop_id": "A"}, {"stop_id": "B"}, {"stop_id": "C"}],
        "links": [
            {"from_stop_id": "A", "to_stop_id": "B", "cost_m": 100},
            {"from_stop_id": "B", "to_stop_id": "C", "cost_m": 200},
        ],
        "terminal_pairs": [{"origin_stop_id": "A", "destination_stop_id": "C"}],
        "required_stop_ids": ["B"],
    }
    try:
        status, result = post_design(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "completed"
    assert result["candidates"][0]["stop_ids"] == ["A", "B", "C"]
    assert result["candidates"][0]["cost_m"] == 300
    assert "network.route" in " ".join(result["limitations"])


def test_design_preview_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_design(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_prepare(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/designs/prepare",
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


def test_network_prepare_endpoint_returns_stop_graph_and_diagnostics(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "road-1",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.8, -1.3], [36.81, -1.3], [36.82, -1.3]],
                },
                "properties": {},
            },
        ],
    }
    stops = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "A", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {}},
            {"type": "Feature", "id": "B", "geometry": {"type": "Point", "coordinates": [36.82, -1.3]}, "properties": {}},
        ],
    }
    try:
        status, result = post_prepare(base_url, {
            "network": network, "stops": stops, "snap_tolerance_m": 50
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "prepared"
    assert result["diagnostics"]["snapped_stop_count"] == 2
    assert len(result["links"]) == 2
    assert result["links"][0]["one_way"] is True


def test_network_prepare_endpoint_rejects_missing_service_token(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_prepare(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_gazette(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/parse",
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


def test_gazette_endpoint_parses_outbound_and_return_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": "1",
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Kikuyu Road–Waithaka, Naivasha Road – Kawangware",
        "return_text": "Race Course –St. Peters, Clavers Church",
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "parsed_needs_review"
    assert [item["direction"] for item in result["directions"]] == ["outbound", "return"]
    assert result["directions"][0]["source_text"] == payload["outbound_text"]


def test_gazette_endpoint_resolves_exact_network_names_and_reports_no_geometry(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "1", "origin": "Kikuyu Town", "destination": "Eastleigh Section 3"},
        "outbound_text": "Kikuyu Road, Unknown Road",
        "network": {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature", "id": "osm-road-1",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Kikuyu Road"},
            }],
        },
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["resolution_summary"]["matched_road_instructions"] == 1
    assert result["resolution_summary"]["unresolved_road_instructions"] == 1
    assert result["resolution_summary"]["geometry_constructed"] is False


def test_gazette_endpoint_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_gazette(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_gazette_reconstruct(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/reconstruct",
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


def test_gazette_reconstruct_endpoint_returns_candidate_geometry_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature", "id": "road-a",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Alpha Road"},
            },
            {
                "type": "Feature", "id": "connector",
                "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                "properties": {},
            },
            {
                "type": "Feature", "id": "road-b",
                "geometry": {"type": "LineString", "coordinates": [[36.82, -1.3], [36.83, -1.3]]},
                "properties": {"name": "Beta Road"},
            },
        ],
    }
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "pilot-1"},
        "directions": [{
            "direction": "outbound",
            "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ],
        }],
    }
    try:
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route, "network": network
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "candidate_needs_review"
    assert result["candidate_geometry"]["features"][0]["geometry"]["type"] == "LineString"
    assert result["source"]["notice_number"] == "16879"
    assert result["candidate_geometry"]["features"][0]["properties"]["gazette_notice_number"] == "16879"
    assert result["geometry_is_operationally_verified"] is False


def test_gazette_reconstruct_endpoint_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_gazette_reconstruct(
            base_url, {"parsed_route": {}, "network": {}}, token="invalid"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_gazette_endpoint_resolves_point_gazetteer_candidates_without_approving_anchors(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": "1", "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Kikuyu Road, Clavers Church",
        "gazetteer": {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature", "id": "terminal-kikuyu",
                "geometry": {"type": "Point", "coordinates": [36.663, -1.245]},
                "properties": {
                    "name": "Kikuyu Town", "aliases": ["Kikuyu"],
                    "source": "terminal-register", "source_version": "2026-01",
                    "licence": "CC-BY-4.0", "feature_type": "terminal",
                },
            }],
        },
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    origin = result["route"]["place_resolution"]["origin"]
    assert origin["status"] == "unique_candidate_needs_review"
    assert origin["matches"][0]["source_id"] == "terminal-kikuyu"
    assert origin["anchor_approved"] is False
    assert result["route"]["place_resolution"]["destination"]["status"] == "unresolved"


def post_gazette_waypoints(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/waypoints/reconstruct",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_gazette_waypoint_graph_endpoint_returns_reviewable_directed_segment(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {"route": {"instruction_anchors": [
            {"sequence": 0, "source_id": "gazette-terminal-a", "coordinates": [36.82, -1.30001],
             "approved": True, "max_snap_distance_m": 20},
            {"sequence": 1, "source_id": "gazette-terminal-b", "coordinates": [36.88, -1.30001],
             "approved": True, "max_snap_distance_m": 20},
        ]}},
        "network": {"type": "FeatureCollection", "features": [{
            "type": "Feature", "id": "road-long",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.9, -1.3]]},
            "properties": {"name": "Long Road"},
        }]},
    }
    try:
        status, result = post_gazette_waypoints(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["status"] == "waypoint_segments_candidate_needs_review"
    assert result["segments"][0]["from_source_id"] == "gazette-terminal-a"
    assert result["segments"][0]["to_source_id"] == "gazette-terminal-b"
    assert result["geometry_is_operationally_verified"] is False


def post_gazette_instruction_waypoints(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/waypoints/instructions/reconstruct",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_gazette_instruction_waypoint_endpoint_enforces_road_stage_order(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {
            "route": {"direction": "outbound", "instruction_anchors": [
                {"sequence": 0, "source_id": "gazette-junction-a",
                 "coordinates": [36.805, -1.30001], "approved": True,
                 "max_snap_distance_m": 20, "road_instruction_sequence": 0},
                {"sequence": 1, "source_id": "gazette-junction-b",
                 "coordinates": [36.825, -1.30001], "approved": True,
                 "max_snap_distance_m": 20, "road_instruction_sequence": 1},
            ]},
            "directions": [{"direction": "outbound", "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ]}],
        },
        "network": {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": "road-a",
             "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
             "properties": {"name": "Alpha Road"}},
            {"type": "Feature", "id": "connector",
             "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
             "properties": {}},
            {"type": "Feature", "id": "road-b",
             "geometry": {"type": "LineString", "coordinates": [[36.82, -1.3], [36.83, -1.3]]},
             "properties": {"name": "Beta Road"}},
        ]},
    }
    try:
        status, result = post_gazette_instruction_waypoints(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["status"] == "ordered_gazette_waypoint_segments_candidate_needs_review"
    segment = result["segments"][0]
    assert segment["road_instruction_sequences"] == [0, 1]
    assert segment["ordered_source_feature_ids"] == ["road-a", "connector", "road-b"]
    assert segment["connector_source_feature_ids"] == ["connector"]


def test_gazette_reconstruction_rejects_a_prohibited_feature_transition(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {
            "route": {"route_id": "turn-restriction-test"},
            "source": {"publication": "Test Gazette"},
            "directions": [{"direction": "outbound", "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ]}],
        },
        "network": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": "road-a",
                 "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                 "properties": {"name": "Alpha Road"}},
                {"type": "Feature", "id": "road-b",
                 "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                 "properties": {"name": "Beta Road"}},
            ],
            "turn_restrictions": [{
                "id": "restriction-1", "from_feature_id": "road-a",
                "via_coordinates": [36.81, -1.3], "to_feature_id": "road-b",
                "restriction": "no_left_turn", "source_id": "osm-relation-123",
            }],
        },
    }
    try:
        status, result = post_gazette_reconstruct(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["directions"][0]["status"] == "blocked_by_turn_restriction"
    assert result["candidate_geometry"]["features"] == []
    assert result["directions"][0]["turn_restriction_violations"][0]["source_id"] == "osm-relation-123"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 1
    assert result["turn_restriction_diagnostics"]["status"] == "evaluated_supplied_records"
    assert result["geometry_is_operationally_verified"] is False


def post_spatial_plan(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/plan",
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


def test_spatial_buffer_plan_api_returns_professional_crs_defaults(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_plan(base_url, {
            "operation": "vector.buffer",
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "planned"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert [step["operation"] for step in result["plan"]["execution_steps"]] == [
        "vector.reproject", "vector.buffer", "vector.reproject"
    ]
    assert result["plan"]["execution_status"] == "planned_not_executed"


def test_spatial_buffer_plan_api_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_spatial_plan(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_buffer_plan_api_rejects_ambiguous_multi_zone_extent(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[35.0, -1.0], [42.0, -1.0]]},
            "properties": {},
        }],
    }
    try:
        status, result = post_spatial_plan(base_url, {
            "operation": "vector.buffer",
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 422
    assert result["error"]["code"] == "spatial_operation_not_plannable"


def post_spatial_artifact(base_url, content, crs="EPSG:32737", token=TOKEN, content_type="application/vnd.tessellatum.spatial-feature-collection+json", extra_headers=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": content_type,
        "X-Foundry-CRS": crs,
    }
    headers.update(extra_headers or {})
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/artifacts",
        data=content,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def post_spatial_execute(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/execute",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_buffer_execute_runs_registered_recipe_and_returns_artifact(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_execute(base_url, {
            "features": features,
            "input_crs": "EPSG:32737",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "succeeded"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert result["result"]["type"] == "FeatureCollection"
    assert result["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert result["result"]["features"][0]["properties"]["name"] == "Nairobi"
    assert result["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert len(result["runs"]) == 1
    assert next(iter(result["runs"].values()))["status"] == "succeeded"
    assert next(iter(result["validation_reports"].values()))["overall_status"] == "passed"


def test_spatial_buffer_execute_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_spatial_execute(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_buffer_execute_reprojects_geographic_input_and_returns_to_source_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-site",
            "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_execute(base_url, {
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "succeeded"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert result["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 4326}
    assert result["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert len(result["runs"]) == 3
    assert all(run["status"] == "succeeded" for run in result["runs"].values())
    assert all(report["overall_status"] == "passed" for report in result["validation_reports"].values())


def test_spatial_operation_discovery_describes_available_and_composed_capabilities(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        with urllib.request.urlopen(f"{base_url}/v1/spatial/operations", timeout=5) as response:
            result = json.loads(response.read())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    operations = {item["operation"]: item for item in result["operations"]}
    assert operations["vector.buffer"]["status"] == "available"
    assert operations["vector.buffer"]["execution"] == "/v1/spatial/operations/execute"
    assert operations["vector.reproject"]["status"] == "available_as_recipe_step"
    assert result["discovery_version"] == "1.1.0"
    assert result["catalog_source"] == "canonical_registered_capability_contracts"
    buffer_contract = operations["vector.buffer"]
    assert buffer_contract["input_ports"][0]["port_id"] == "features"
    assert buffer_contract["parameter_schema"]["required"] == ["distance", "unit"]
    assert buffer_contract["output_ports"][0]["port_id"] == "result"
    assert "Input CRS equals the projected measurement CRS." in buffer_contract["preconditions"]
    assert "Every output geometry is non-empty and valid." in buffer_contract["validation_requirements"]


def get_spatial_execution(base_url, execution_id, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/executions/{urllib.parse.quote(execution_id, safe=':')}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_buffer_can_chain_from_an_immutable_artifact_reference(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        first_status, first = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737",
            "distance": 500, "unit": "metres",
        })
        assert first_status == 200, first
        second_status, second = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": first["artifact"]["artifact_id"],
                "version": first["artifact"]["version"],
            },
            "distance": 250,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert second_status == 200, second
    assert second["status"] == "succeeded"
    assert second["plan"]["input_crs"] == first["artifact"]["spatial"]["crs"]
    assert second["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert second["artifact"]["artifact_id"] != first["artifact"]["artifact_id"]


def test_spatial_buffer_rejects_conflicting_artifact_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {},
        }],
    }
    try:
        first_status, first = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737", "distance": 100,
        })
        assert first_status == 200, first
        status, result = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": first["artifact"]["artifact_id"],
                "version": first["artifact"]["version"],
            },
            "input_crs": "EPSG:4326",
            "distance": 100,
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 422
    assert "conflicts" in result["error"]["message"]


def test_spatial_execution_can_be_retrieved_after_execute_response(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, executed = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737",
            "distance": 500, "unit": "metres",
        })
        assert status == 200, executed
        retrieved_status, retrieved = get_spatial_execution(base_url, executed["execution_id"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert retrieved_status == 200
    assert retrieved["execution_id"] == executed["execution_id"]
    assert retrieved["status"] == "succeeded"
    assert len(retrieved["runs"]) == 1
    assert len(retrieved["validation_reports"]) == 3
    assert len(retrieved["artifacts"]) == 1
    assert retrieved["result"]["features"][0]["properties"]["name"] == "Nairobi"


def test_spatial_execution_retrieval_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_execution(
            base_url, "recipe-execution:00000000-0000-0000-0000-000000000000",
            token="invalid",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_execution_retrieval_returns_not_found_for_unknown_id(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_execution(
            base_url, "recipe-execution:00000000-0000-0000-0000-000000000000"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 404
    assert result["error"]["code"] == "execution_not_found"

def get_spatial_artifact_inspection(base_url, artifact_id, version, token=TOKEN):
    path = f"/v1/spatial/artifacts/{urllib.parse.quote(artifact_id, safe='')}/{urllib.parse.quote(version, safe='')}/inspect"
    request = urllib.request.Request(
        f"{base_url}{path}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_artifact_inspection_returns_summary_without_geometry_payload(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {"name": "Nairobi", "kind": "site"}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320100, 9850100]}, "properties": {"kind": "site"}},
        ],
    }
    try:
        status, executed = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737", "distance": 100,
        })
        assert status == 200, executed
        inspected_status, inspected = get_spatial_artifact_inspection(
            base_url, executed["artifact"]["artifact_id"], executed["artifact"]["version"]
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert inspected_status == 200
    assert inspected["vector"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert inspected["vector"]["feature_count"] == 2
    assert inspected["vector"]["geometry_types"] == ["Polygon"]
    assert inspected["vector"]["bounds"] is not None
    assert inspected["vector"]["null_geometry_count"] == 0
    assert inspected["vector"]["valid_geometry_count"] == 2
    assert inspected["vector"]["invalid_geometry_count"] == 0
    assert inspected["vector"]["property_fields"] == ["kind", "name"]
    assert inspected["inspection"] == {"content_checksum_verified": True, "artifact_modified": False}
    assert "features" not in inspected


def test_spatial_artifact_inspection_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_artifact_inspection(
            base_url, "missing-artifact", "1.0.0", token="invalid"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_artifact_inspection_returns_not_found_for_unknown_version(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_artifact_inspection(
            base_url, "missing-artifact", "1.0.0"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 404
    assert result["error"]["code"] == "artifact_not_found"




def test_spatial_artifact_upload_can_be_chained_into_buffer_execution(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {"name": "Nairobi"}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320100, 9850100]}, "properties": {"name": "Westlands"}},
        ],
    }
    try:
        upload_status, uploaded = post_spatial_artifact(
            base_url, json.dumps(features).encode("utf-8"),
            extra_headers={
                "X-Foundry-Source-URI": "https://example.org/roads.geojson",
                "X-Foundry-License": "ODbL-1.0",
                "X-Foundry-Attribution": "Example mapping contributors",
            },
        )
        assert upload_status == 201, uploaded
        artifact_ref = {
            "artifact_id": uploaded["artifact"]["artifact_id"],
            "version": uploaded["artifact"]["version"],
        }
        execute_status, executed = post_spatial_execute(base_url, {
            "input_artifact": artifact_ref,
            "distance": 250,
            "unit": "metres",
        })
        inspect_status, inspected = get_spatial_artifact_inspection(
            base_url, executed["artifact"]["artifact_id"], executed["artifact"]["version"]
        ) if execute_status == 200 else (None, {})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert uploaded["artifact"]["size_bytes"] > 0
    assert uploaded["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert uploaded["artifact"]["rights"]["license_id"] == "ODbL-1.0"
    assert uploaded["artifact"]["rights"]["attribution"] == "Example mapping contributors"
    assert uploaded["inspection"]["feature_count"] == 2
    assert uploaded["inspection"]["content_checksum_recorded"] is True
    assert execute_status == 200, executed
    assert executed["input_artifact"] == artifact_ref
    assert executed["status"] == "succeeded"
    assert inspect_status == 200
    assert inspected["vector"]["geometry_types"] == ["Polygon"]


def test_spatial_artifact_upload_requires_authentication_and_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = json.dumps({
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {}}],
    }).encode("utf-8")
    try:
        auth_status, auth_result = post_spatial_artifact(base_url, payload, token="invalid")
        crs_status, crs_result = post_spatial_artifact(base_url, payload, crs="")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert auth_status == 401
    assert auth_result["error"]["code"] == "unauthorized"
    assert crs_status == 400
    assert crs_result["error"]["code"] == "missing_crs"


def test_spatial_artifact_upload_rejects_invalid_geojson_and_media_type(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        invalid_status, invalid = post_spatial_artifact(base_url, b'{"type":"FeatureCollection","features":[]}')
        media_status, media = post_spatial_artifact(
            base_url, b"{}", content_type="application/json"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert invalid_status == 422
    assert invalid["error"]["code"] == "spatial_artifact_upload_rejected"
    assert media_status == 415
    assert media["error"]["code"] == "unsupported_media_type"



def test_spatial_artifact_upload_rejects_empty_geometries_and_invalid_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    empty_geometry = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": []},
            "properties": {},
        }],
    }
    valid_geometry = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {},
        }],
    }
    try:
        empty_status, empty_result = post_spatial_artifact(
            base_url, json.dumps(empty_geometry).encode("utf-8")
        )
        crs_status, crs_result = post_spatial_artifact(
            base_url, json.dumps(valid_geometry).encode("utf-8"), crs="not-a-crs"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert empty_status == 422
    assert empty_result["error"]["code"] == "spatial_artifact_upload_rejected"
    assert crs_status == 422
    assert crs_result["error"]["code"] == "spatial_artifact_upload_rejected"


def post_osm_acquisition(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/sources/openstreetmap/acquisitions",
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


def post_osm_way_acquisition(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/sources/openstreetmap/route-ways",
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


def _osm_overpass_response():
    return json.dumps({
        "version": 0.6,
        "generator": "Overpass API",
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {
                "type": "way", "id": 100, "version": 4,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Example Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.80},
                    {"lat": -1.31, "lon": 36.81},
                ],
            },
            {
                "type": "relation", "id": 200,
                "tags": {"type": "restriction", "restriction": "no_left_turn"},
                "members": [{"type": "way", "ref": 100, "role": "from"}],
            },
        ],
    }).encode()


def test_authenticated_osm_acquisition_archives_and_chains_spatial_artifact(tmp_path):
    calls = []

    def transport(endpoint, payload, timeout, user_agent):
        calls.append((endpoint, payload, timeout, user_agent))
        return _osm_overpass_response()

    server, thread, base_url = start_server(tmp_path, osm_transport=transport)
    try:
        status, result = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        roads_ref = result["artifacts"]["roads"]
        execute_status, executed = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": roads_ref["artifact_id"],
                "version": roads_ref["version"],
            },
            "distance": 100,
            "unit": "metres",
        }) if status == 201 else (None, {})
        inspect_status, inspected = get_spatial_artifact_inspection(
            base_url, roads_ref["artifact_id"], roads_ref["version"]
        ) if status == 201 else (None, {})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201, result
    assert result["status"] == "acquired"
    assert len(calls) == 1
    assert calls[0][0] == "https://overpass-api.de/api/interpreter"
    assert "TessellatumFoundry" in calls[0][3]
    assert set(result["artifacts"]) == {"raw", "roads", "restrictions", "manifest"}
    assert result["evidence"]["source"]["record_id"] == "openstreetmap"
    assert result["evidence"]["acquisition"]["record_id"] == result["acquisition"]["acquisition_id"]
    assert result["review"]["status"] == "source_acquired_not_network_approved"
    assert "features" not in result
    assert result["acquisition"]["road_feature_count"] == 1
    assert result["acquisition"]["restriction_relation_count"] == 1
    assert execute_status == 200, executed
    assert executed["status"] == "succeeded"
    assert executed["input_artifact"] == {
        "artifact_id": roads_ref["artifact_id"], "version": roads_ref["version"]
    }
    assert executed["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert inspect_status == 200, inspected
    assert inspected["vector"]["crs"] == {"authority": "EPSG", "code": 4326}
    assert inspected["vector"]["feature_count"] == 1
    assert inspected["vector"]["geometry_types"] == ["LineString"]
    assert inspected["inspection"] == {
        "content_checksum_verified": True, "artifact_modified": False
    }


def test_osm_acquisition_requires_authentication_and_exact_bbox_shape(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    try:
        auth_status, auth_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}},
            token="invalid",
        )
        shape_status, shape_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}, "endpoint": "https://attacker.example"},
        )
        bbox_status, bbox_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 37.3, "north": -1.2}},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert auth_status == 401
    assert auth_result["error"]["code"] == "unauthorized"
    assert shape_status == 400
    assert shape_result["error"]["code"] == "invalid_request"
    assert bbox_status == 422
    assert bbox_result["error"]["code"] == "invalid_acquisition_area"


def test_osm_acquisition_provider_failure_is_not_archived(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: b'{"remark":"query timeout","elements":[]}'
    )
    try:
        status, result = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 502
    assert result["error"]["code"] == "osm_provider_unavailable_or_incomplete"


def test_gazette_reconstruction_consumes_paired_immutable_osm_artifacts(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "pilot-1"},
        "directions": [{
            "direction": "outbound",
            "instructions": [{
                "sequence": 0,
                "instruction_type": "road",
                "source_text": "Example Road",
                "resolution_status": "matched",
                "matches": [{"feature_id": "way/100"}],
            }],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "candidate_needs_review"
    assert result["candidate_geometry"]["type"] == "FeatureCollection"
    assert result["network_source_lineage"]["acquisition_id"] == acquisition["acquisition"]["acquisition_id"]
    assert result["network_source_lineage"]["roads"]["checksum"]
    assert result["network_source_lineage"]["restrictions"]["checksum"]
    assert result["network_source_lineage"]["licence"] == "ODbL-1.0"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 0
    assert result["turn_restriction_diagnostics"]["source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["unresolved_source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["status"] == "source_relations_require_manual_review"
    assert result["geometry_is_operationally_verified"] is False
    assert any("bounding box" in item.lower() for item in result["review_requirements"])


def test_gazette_reconstruction_enforces_resolved_osm_turn_restriction_from_artifacts(tmp_path):
    document = {
        "version": 0.6,
        "generator": "Overpass API",
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {
                "type": "way", "id": 100, "version": 1,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Alpha Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.80},
                    {"lat": -1.30, "lon": 36.81},
                ],
            },
            {
                "type": "way", "id": 101, "version": 1,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Beta Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.81},
                    {"lat": -1.30, "lon": 36.82},
                ],
            },
            {
                "type": "relation", "id": 200,
                "tags": {"type": "restriction", "restriction": "no_straight_on"},
                "members": [
                    {"type": "way", "ref": 100, "role": "from"},
                    {"type": "node", "ref": 300, "role": "via", "lon": 36.81, "lat": -1.30},
                    {"type": "way", "ref": 101, "role": "to"},
                ],
            },
        ],
    }
    server, thread, base_url = start_server(
        tmp_path,
        osm_transport=lambda *_: json.dumps(document).encode("utf-8"),
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "resolved-turn-test"},
        "directions": [{
            "direction": "outbound",
            "instructions": [
                {
                    "sequence": 0, "instruction_type": "road",
                    "source_text": "Alpha Road", "resolution_status": "matched",
                    "matches": [{"feature_id": "way/100"}],
                },
                {
                    "sequence": 1, "instruction_type": "road",
                    "source_text": "Beta Road", "resolution_status": "matched",
                    "matches": [{"feature_id": "way/101"}],
                },
            ],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "no_complete_candidate"
    assert result["directions"][0]["status"] == "blocked_by_turn_restriction"
    assert result["directions"][0]["geometry"] is None
    assert result["directions"][0]["turn_restriction_violations"][0]["source_id"] == "relation/200"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 1
    assert result["turn_restriction_diagnostics"]["source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["unresolved_source_relation_count"] == 0
    assert result["turn_restriction_diagnostics"]["status"] == "evaluated_supplied_records"
    assert result["network_source_lineage"]["roads"]["checksum"]
    assert result["network_source_lineage"]["restrictions"]["checksum"]
    assert result["geometry_is_operationally_verified"] is False


def test_gazette_reconstruction_resolves_unmatched_road_names_from_osm_artifact(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "unmatched-road-test"},
        "directions": [{
            "direction": "outbound",
            "instructions": [{
                "sequence": 0,
                "instruction_type": "road",
                "source_text": "Example Road",
                "normalized_text": "example road",
                "resolution_status": "unresolved",
                "matches": [],
            }],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["road_name_resolution"] == {
        "matched_road_instructions": 1,
        "ambiguous_road_instructions": 0,
        "unresolved_road_instructions": 0,
        "geometry_constructed": False,
    }
    resolved = result["resolved_route_specification"]["directions"][0]["instructions"][0]
    assert resolved["resolution_status"] == "matched"
    assert resolved["matches"][0]["feature_id"] == "way/100"
    assert result["status"] == "candidate_needs_review"
    assert result["geometry_is_operationally_verified"] is False
    assert result["network_source_lineage"]["roads"]["checksum"]


def test_gazette_reconstruction_rejects_mismatched_osm_artifact_acquisitions(tmp_path):
    responses = [_osm_overpass_response(), _osm_overpass_response().replace(b"Example Road", b"Other Road")]
    def transport(*_):
        return responses.pop(0)

    server, thread, base_url = start_server(tmp_path, osm_transport=transport)
    parsed_route = {
        "source": {"publication": "Kenya Gazette", "notice_number": "16879"},
        "route": {"route_id": "pilot-1"},
        "directions": [{"direction": "outbound", "instructions": []}],
    }
    try:
        first_status, first = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        second_status, second = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert first_status == second_status == 201
        bad_status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": first["artifacts"]["roads"]["artifact_id"],
                    "version": first["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": second["artifacts"]["restrictions"]["artifact_id"],
                    "version": second["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert bad_status == 422
    assert result["error"]["code"] == "network_artifact_rejected"
    assert "same OSM acquisition" in result["error"]["message"]


def post_endpoint(base_url, path, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}{path}",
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


def _store_review_test_roads(tmp_path):
    from tessellatum_foundry import LocalFoundry

    foundry = LocalFoundry(tmp_path / "data", network_route_worker=FakeRouteWorker())
    roads = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "way/101",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Main Road"},
            }
        ],
    }
    artifact = foundry.store_artifact(
        artifact_id="test.osm.roads",
        version="1.0.0",
        content=json.dumps(roads, separators=(",", ":")).encode(),
        created_by="test",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        format_name="GeoJSON FeatureCollection",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326}, "geometry_types": ["LineString"]},
        rights={"license_id": "ODbL-1.0", "attribution": "© OpenStreetMap contributors"},
        metadata={"artifact_role": "derived_road_network", "acquisition_id": "test-acquisition-1"},
    )
    return {"artifact_id": artifact["artifact_id"], "version": artifact["version"]}


def test_gazette_review_creation_persists_separate_direction_queues(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road",
        return_text="Unmatched Return Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201
    assert result["status"] == "review_queues_created"
    assert [item["queue"]["direction"] for item in result["directions"]] == ["outbound", "return"]
    outbound, returning = result["directions"]
    assert outbound["queue"]["instructions"][0]["candidates"][0]["source_id"] == "way/101"
    assert outbound["queue"]["instructions"][0]["selected_source_id"] is None
    assert returning["queue"]["instructions"][0]["status"] == "unresolved"
    assert returning["readiness"]["ready_for_network_reconstruction"] is False
    assert all(item["artifact"]["metadata"]["artifact_role"] == "gazette_route_review_queue" for item in result["directions"])


def test_gazette_review_decision_creates_immutable_snapshot_and_readiness(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        status, created = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
        assert status == 201
        original = created["directions"][0]["artifact"]
        status, decided = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/decisions",
            {
                "queue_artifact": {"artifact_id": original["artifact_id"], "version": original["version"]},
                "instruction_id": "outbound-0000",
                "source_id": "way/101",
                "decision": "select",
                "reviewer": "trusted-user-42",
                "reviewed_at": "2026-12-12T12:00:00Z",
                "rationale": "Checked the Gazette road instruction against the source map.",
            },
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201
    assert decided["status"] == "decision_recorded"
    assert decided["artifact"]["artifact_id"] != original["artifact_id"]
    assert decided["artifact"]["metadata"]["parent_queue_artifact"]["artifact_id"] == original["artifact_id"]
    assert decided["readiness"]["ready_for_network_reconstruction"] is True
    assert decided["readiness"]["route_approval_status"] == "not_approved"
    assert decided["queue"]["instructions"][0]["selected_source_id"] == "way/101"


def test_gazette_review_decision_rejects_forged_candidate_reference(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        _, created = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
        original = created["directions"][0]["artifact"]
        status, result = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/decisions",
            {
                "queue_artifact": {"artifact_id": original["artifact_id"], "version": original["version"]},
                "instruction_id": "outbound-0000",
                "source_id": "way/999",
                "decision": "select",
                "reviewer": "trusted-user-42",
                "reviewed_at": "2026-12-12T12:00:00Z",
                "rationale": "This source feature was not in the candidate set.",
            },
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 422
    assert result["error"]["code"] == "gazette_review_decision_rejected"


def _store_review_test_restrictions(tmp_path):
    from tessellatum_foundry import LocalFoundry

    foundry = LocalFoundry(tmp_path / "data", network_route_worker=FakeRouteWorker())
    document = {"type": "FeatureCollection", "features": []}
    artifact = foundry.store_artifact(
        artifact_id="test.osm.restrictions",
        version="1.0.0",
        content=json.dumps(document, separators=(",", ":")).encode(),
        created_by="test",
        media_type="application/json",
        format_name="OSM turn restriction relations",
        rights={"license_id": "ODbL-1.0", "attribution": "© OpenStreetMap contributors"},
        metadata={
            "artifact_role": "turn_restriction_relations",
            "acquisition_id": "test-acquisition-1",
        },
    )
    return {"artifact_id": artifact["artifact_id"], "version": artifact["version"]}


def test_reviewed_gazette_reconstruction_requires_road_selection_and_stores_candidate(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    restrictions_ref = _store_review_test_restrictions(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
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
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_route_api_rejects_unknown_request_parameters(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post(base_url, {"stops": STOPS, "provider": "choose-me"})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 400
    assert result["error"]["code"] == "invalid_request"


def test_route_api_rejects_oversized_body_before_reading_it(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        request = urllib.request.Request(
            f"{base_url}/v1/network/routes",
            data=b"x",
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
                "Content-Length": str(2 * 1024 * 1024 + 1),
            },
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=5)
            raise AssertionError("Expected oversized request to be rejected.")
        except urllib.error.HTTPError as error:
            assert error.code == 413
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_route_api_health_check_does_not_require_provider_request(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        with urllib.request.urlopen(f"{base_url}/healthz", timeout=5) as response:
            payload = json.loads(response.read())
            assert response.status == 200
            assert payload["status"] == "ok"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def post_design(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/designs/preview",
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


def test_design_preview_assembles_candidate_corridor_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "stops": [{"stop_id": "A"}, {"stop_id": "B"}, {"stop_id": "C"}],
        "links": [
            {"from_stop_id": "A", "to_stop_id": "B", "cost_m": 100},
            {"from_stop_id": "B", "to_stop_id": "C", "cost_m": 200},
        ],
        "terminal_pairs": [{"origin_stop_id": "A", "destination_stop_id": "C"}],
        "required_stop_ids": ["B"],
    }
    try:
        status, result = post_design(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "completed"
    assert result["candidates"][0]["stop_ids"] == ["A", "B", "C"]
    assert result["candidates"][0]["cost_m"] == 300
    assert "network.route" in " ".join(result["limitations"])


def test_design_preview_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_design(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_prepare(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/designs/prepare",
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


def test_network_prepare_endpoint_returns_stop_graph_and_diagnostics(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "road-1",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.8, -1.3], [36.81, -1.3], [36.82, -1.3]],
                },
                "properties": {},
            },
        ],
    }
    stops = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "A", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {}},
            {"type": "Feature", "id": "B", "geometry": {"type": "Point", "coordinates": [36.82, -1.3]}, "properties": {}},
        ],
    }
    try:
        status, result = post_prepare(base_url, {
            "network": network, "stops": stops, "snap_tolerance_m": 50
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "prepared"
    assert result["diagnostics"]["snapped_stop_count"] == 2
    assert len(result["links"]) == 2
    assert result["links"][0]["one_way"] is True


def test_network_prepare_endpoint_rejects_missing_service_token(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_prepare(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_gazette(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/parse",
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


def test_gazette_endpoint_parses_outbound_and_return_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": "1",
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Kikuyu Road–Waithaka, Naivasha Road – Kawangware",
        "return_text": "Race Course –St. Peters, Clavers Church",
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "parsed_needs_review"
    assert [item["direction"] for item in result["directions"]] == ["outbound", "return"]
    assert result["directions"][0]["source_text"] == payload["outbound_text"]


def test_gazette_endpoint_resolves_exact_network_names_and_reports_no_geometry(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "1", "origin": "Kikuyu Town", "destination": "Eastleigh Section 3"},
        "outbound_text": "Kikuyu Road, Unknown Road",
        "network": {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature", "id": "osm-road-1",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Kikuyu Road"},
            }],
        },
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["resolution_summary"]["matched_road_instructions"] == 1
    assert result["resolution_summary"]["unresolved_road_instructions"] == 1
    assert result["resolution_summary"]["geometry_constructed"] is False


def test_gazette_endpoint_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_gazette(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_gazette_reconstruct(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/reconstruct",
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


def test_gazette_reconstruct_endpoint_returns_candidate_geometry_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature", "id": "road-a",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Alpha Road"},
            },
            {
                "type": "Feature", "id": "connector",
                "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                "properties": {},
            },
            {
                "type": "Feature", "id": "road-b",
                "geometry": {"type": "LineString", "coordinates": [[36.82, -1.3], [36.83, -1.3]]},
                "properties": {"name": "Beta Road"},
            },
        ],
    }
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "pilot-1"},
        "directions": [{
            "direction": "outbound",
            "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ],
        }],
    }
    try:
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route, "network": network
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "candidate_needs_review"
    assert result["candidate_geometry"]["features"][0]["geometry"]["type"] == "LineString"
    assert result["source"]["notice_number"] == "16879"
    assert result["candidate_geometry"]["features"][0]["properties"]["gazette_notice_number"] == "16879"
    assert result["geometry_is_operationally_verified"] is False


def test_gazette_reconstruct_endpoint_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_gazette_reconstruct(
            base_url, {"parsed_route": {}, "network": {}}, token="invalid"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_gazette_endpoint_resolves_point_gazetteer_candidates_without_approving_anchors(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": "1", "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Kikuyu Road, Clavers Church",
        "gazetteer": {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature", "id": "terminal-kikuyu",
                "geometry": {"type": "Point", "coordinates": [36.663, -1.245]},
                "properties": {
                    "name": "Kikuyu Town", "aliases": ["Kikuyu"],
                    "source": "terminal-register", "source_version": "2026-01",
                    "licence": "CC-BY-4.0", "feature_type": "terminal",
                },
            }],
        },
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    origin = result["route"]["place_resolution"]["origin"]
    assert origin["status"] == "unique_candidate_needs_review"
    assert origin["matches"][0]["source_id"] == "terminal-kikuyu"
    assert origin["anchor_approved"] is False
    assert result["route"]["place_resolution"]["destination"]["status"] == "unresolved"


def post_gazette_waypoints(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/waypoints/reconstruct",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_gazette_waypoint_graph_endpoint_returns_reviewable_directed_segment(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {"route": {"instruction_anchors": [
            {"sequence": 0, "source_id": "gazette-terminal-a", "coordinates": [36.82, -1.30001],
             "approved": True, "max_snap_distance_m": 20},
            {"sequence": 1, "source_id": "gazette-terminal-b", "coordinates": [36.88, -1.30001],
             "approved": True, "max_snap_distance_m": 20},
        ]}},
        "network": {"type": "FeatureCollection", "features": [{
            "type": "Feature", "id": "road-long",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.9, -1.3]]},
            "properties": {"name": "Long Road"},
        }]},
    }
    try:
        status, result = post_gazette_waypoints(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["status"] == "waypoint_segments_candidate_needs_review"
    assert result["segments"][0]["from_source_id"] == "gazette-terminal-a"
    assert result["segments"][0]["to_source_id"] == "gazette-terminal-b"
    assert result["geometry_is_operationally_verified"] is False


def post_gazette_instruction_waypoints(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/waypoints/instructions/reconstruct",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_gazette_instruction_waypoint_endpoint_enforces_road_stage_order(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {
            "route": {"direction": "outbound", "instruction_anchors": [
                {"sequence": 0, "source_id": "gazette-junction-a",
                 "coordinates": [36.805, -1.30001], "approved": True,
                 "max_snap_distance_m": 20, "road_instruction_sequence": 0},
                {"sequence": 1, "source_id": "gazette-junction-b",
                 "coordinates": [36.825, -1.30001], "approved": True,
                 "max_snap_distance_m": 20, "road_instruction_sequence": 1},
            ]},
            "directions": [{"direction": "outbound", "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ]}],
        },
        "network": {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": "road-a",
             "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
             "properties": {"name": "Alpha Road"}},
            {"type": "Feature", "id": "connector",
             "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
             "properties": {}},
            {"type": "Feature", "id": "road-b",
             "geometry": {"type": "LineString", "coordinates": [[36.82, -1.3], [36.83, -1.3]]},
             "properties": {"name": "Beta Road"}},
        ]},
    }
    try:
        status, result = post_gazette_instruction_waypoints(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["status"] == "ordered_gazette_waypoint_segments_candidate_needs_review"
    segment = result["segments"][0]
    assert segment["road_instruction_sequences"] == [0, 1]
    assert segment["ordered_source_feature_ids"] == ["road-a", "connector", "road-b"]
    assert segment["connector_source_feature_ids"] == ["connector"]


def test_gazette_reconstruction_rejects_a_prohibited_feature_transition(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {
            "route": {"route_id": "turn-restriction-test"},
            "source": {"publication": "Test Gazette"},
            "directions": [{"direction": "outbound", "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ]}],
        },
        "network": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": "road-a",
                 "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                 "properties": {"name": "Alpha Road"}},
                {"type": "Feature", "id": "road-b",
                 "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                 "properties": {"name": "Beta Road"}},
            ],
            "turn_restrictions": [{
                "id": "restriction-1", "from_feature_id": "road-a",
                "via_coordinates": [36.81, -1.3], "to_feature_id": "road-b",
                "restriction": "no_left_turn", "source_id": "osm-relation-123",
            }],
        },
    }
    try:
        status, result = post_gazette_reconstruct(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["directions"][0]["status"] == "blocked_by_turn_restriction"
    assert result["candidate_geometry"]["features"] == []
    assert result["directions"][0]["turn_restriction_violations"][0]["source_id"] == "osm-relation-123"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 1
    assert result["turn_restriction_diagnostics"]["status"] == "evaluated_supplied_records"
    assert result["geometry_is_operationally_verified"] is False


def post_spatial_plan(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/plan",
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


def test_spatial_buffer_plan_api_returns_professional_crs_defaults(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_plan(base_url, {
            "operation": "vector.buffer",
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "planned"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert [step["operation"] for step in result["plan"]["execution_steps"]] == [
        "vector.reproject", "vector.buffer", "vector.reproject"
    ]
    assert result["plan"]["execution_status"] == "planned_not_executed"


def test_spatial_buffer_plan_api_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_spatial_plan(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_buffer_plan_api_rejects_ambiguous_multi_zone_extent(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[35.0, -1.0], [42.0, -1.0]]},
            "properties": {},
        }],
    }
    try:
        status, result = post_spatial_plan(base_url, {
            "operation": "vector.buffer",
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 422
    assert result["error"]["code"] == "spatial_operation_not_plannable"


def post_spatial_artifact(base_url, content, crs="EPSG:32737", token=TOKEN, content_type="application/vnd.tessellatum.spatial-feature-collection+json", extra_headers=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": content_type,
        "X-Foundry-CRS": crs,
    }
    headers.update(extra_headers or {})
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/artifacts",
        data=content,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def post_spatial_execute(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/execute",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_buffer_execute_runs_registered_recipe_and_returns_artifact(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_execute(base_url, {
            "features": features,
            "input_crs": "EPSG:32737",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "succeeded"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert result["result"]["type"] == "FeatureCollection"
    assert result["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert result["result"]["features"][0]["properties"]["name"] == "Nairobi"
    assert result["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert len(result["runs"]) == 1
    assert next(iter(result["runs"].values()))["status"] == "succeeded"
    assert next(iter(result["validation_reports"].values()))["overall_status"] == "passed"


def test_spatial_buffer_execute_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_spatial_execute(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_buffer_execute_reprojects_geographic_input_and_returns_to_source_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-site",
            "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_execute(base_url, {
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "succeeded"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert result["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 4326}
    assert result["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert len(result["runs"]) == 3
    assert all(run["status"] == "succeeded" for run in result["runs"].values())
    assert all(report["overall_status"] == "passed" for report in result["validation_reports"].values())


def test_spatial_operation_discovery_describes_available_and_composed_capabilities(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        with urllib.request.urlopen(f"{base_url}/v1/spatial/operations", timeout=5) as response:
            result = json.loads(response.read())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    operations = {item["operation"]: item for item in result["operations"]}
    assert operations["vector.buffer"]["status"] == "available"
    assert operations["vector.buffer"]["execution"] == "/v1/spatial/operations/execute"
    assert operations["vector.reproject"]["status"] == "available_as_recipe_step"
    assert result["discovery_version"] == "1.1.0"
    assert result["catalog_source"] == "canonical_registered_capability_contracts"
    buffer_contract = operations["vector.buffer"]
    assert buffer_contract["input_ports"][0]["port_id"] == "features"
    assert buffer_contract["parameter_schema"]["required"] == ["distance", "unit"]
    assert buffer_contract["output_ports"][0]["port_id"] == "result"
    assert "Input CRS equals the projected measurement CRS." in buffer_contract["preconditions"]
    assert "Every output geometry is non-empty and valid." in buffer_contract["validation_requirements"]


def get_spatial_execution(base_url, execution_id, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/executions/{urllib.parse.quote(execution_id, safe=':')}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_buffer_can_chain_from_an_immutable_artifact_reference(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        first_status, first = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737",
            "distance": 500, "unit": "metres",
        })
        assert first_status == 200, first
        second_status, second = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": first["artifact"]["artifact_id"],
                "version": first["artifact"]["version"],
            },
            "distance": 250,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert second_status == 200, second
    assert second["status"] == "succeeded"
    assert second["plan"]["input_crs"] == first["artifact"]["spatial"]["crs"]
    assert second["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert second["artifact"]["artifact_id"] != first["artifact"]["artifact_id"]


def test_spatial_buffer_rejects_conflicting_artifact_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {},
        }],
    }
    try:
        first_status, first = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737", "distance": 100,
        })
        assert first_status == 200, first
        status, result = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": first["artifact"]["artifact_id"],
                "version": first["artifact"]["version"],
            },
            "input_crs": "EPSG:4326",
            "distance": 100,
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 422
    assert "conflicts" in result["error"]["message"]


def test_spatial_execution_can_be_retrieved_after_execute_response(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, executed = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737",
            "distance": 500, "unit": "metres",
        })
        assert status == 200, executed
        retrieved_status, retrieved = get_spatial_execution(base_url, executed["execution_id"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert retrieved_status == 200
    assert retrieved["execution_id"] == executed["execution_id"]
    assert retrieved["status"] == "succeeded"
    assert len(retrieved["runs"]) == 1
    assert len(retrieved["validation_reports"]) == 3
    assert len(retrieved["artifacts"]) == 1
    assert retrieved["result"]["features"][0]["properties"]["name"] == "Nairobi"


def test_spatial_execution_retrieval_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_execution(
            base_url, "recipe-execution:00000000-0000-0000-0000-000000000000",
            token="invalid",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_execution_retrieval_returns_not_found_for_unknown_id(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_execution(
            base_url, "recipe-execution:00000000-0000-0000-0000-000000000000"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 404
    assert result["error"]["code"] == "execution_not_found"

def get_spatial_artifact_inspection(base_url, artifact_id, version, token=TOKEN):
    path = f"/v1/spatial/artifacts/{urllib.parse.quote(artifact_id, safe='')}/{urllib.parse.quote(version, safe='')}/inspect"
    request = urllib.request.Request(
        f"{base_url}{path}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_artifact_inspection_returns_summary_without_geometry_payload(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {"name": "Nairobi", "kind": "site"}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320100, 9850100]}, "properties": {"kind": "site"}},
        ],
    }
    try:
        status, executed = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737", "distance": 100,
        })
        assert status == 200, executed
        inspected_status, inspected = get_spatial_artifact_inspection(
            base_url, executed["artifact"]["artifact_id"], executed["artifact"]["version"]
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert inspected_status == 200
    assert inspected["vector"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert inspected["vector"]["feature_count"] == 2
    assert inspected["vector"]["geometry_types"] == ["Polygon"]
    assert inspected["vector"]["bounds"] is not None
    assert inspected["vector"]["null_geometry_count"] == 0
    assert inspected["vector"]["valid_geometry_count"] == 2
    assert inspected["vector"]["invalid_geometry_count"] == 0
    assert inspected["vector"]["property_fields"] == ["kind", "name"]
    assert inspected["inspection"] == {"content_checksum_verified": True, "artifact_modified": False}
    assert "features" not in inspected


def test_spatial_artifact_inspection_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_artifact_inspection(
            base_url, "missing-artifact", "1.0.0", token="invalid"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_artifact_inspection_returns_not_found_for_unknown_version(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_artifact_inspection(
            base_url, "missing-artifact", "1.0.0"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 404
    assert result["error"]["code"] == "artifact_not_found"




def test_spatial_artifact_upload_can_be_chained_into_buffer_execution(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {"name": "Nairobi"}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320100, 9850100]}, "properties": {"name": "Westlands"}},
        ],
    }
    try:
        upload_status, uploaded = post_spatial_artifact(
            base_url, json.dumps(features).encode("utf-8"),
            extra_headers={
                "X-Foundry-Source-URI": "https://example.org/roads.geojson",
                "X-Foundry-License": "ODbL-1.0",
                "X-Foundry-Attribution": "Example mapping contributors",
            },
        )
        assert upload_status == 201, uploaded
        artifact_ref = {
            "artifact_id": uploaded["artifact"]["artifact_id"],
            "version": uploaded["artifact"]["version"],
        }
        execute_status, executed = post_spatial_execute(base_url, {
            "input_artifact": artifact_ref,
            "distance": 250,
            "unit": "metres",
        })
        inspect_status, inspected = get_spatial_artifact_inspection(
            base_url, executed["artifact"]["artifact_id"], executed["artifact"]["version"]
        ) if execute_status == 200 else (None, {})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert uploaded["artifact"]["size_bytes"] > 0
    assert uploaded["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert uploaded["artifact"]["rights"]["license_id"] == "ODbL-1.0"
    assert uploaded["artifact"]["rights"]["attribution"] == "Example mapping contributors"
    assert uploaded["inspection"]["feature_count"] == 2
    assert uploaded["inspection"]["content_checksum_recorded"] is True
    assert execute_status == 200, executed
    assert executed["input_artifact"] == artifact_ref
    assert executed["status"] == "succeeded"
    assert inspect_status == 200
    assert inspected["vector"]["geometry_types"] == ["Polygon"]


def test_spatial_artifact_upload_requires_authentication_and_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = json.dumps({
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {}}],
    }).encode("utf-8")
    try:
        auth_status, auth_result = post_spatial_artifact(base_url, payload, token="invalid")
        crs_status, crs_result = post_spatial_artifact(base_url, payload, crs="")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert auth_status == 401
    assert auth_result["error"]["code"] == "unauthorized"
    assert crs_status == 400
    assert crs_result["error"]["code"] == "missing_crs"


def test_spatial_artifact_upload_rejects_invalid_geojson_and_media_type(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        invalid_status, invalid = post_spatial_artifact(base_url, b'{"type":"FeatureCollection","features":[]}')
        media_status, media = post_spatial_artifact(
            base_url, b"{}", content_type="application/json"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert invalid_status == 422
    assert invalid["error"]["code"] == "spatial_artifact_upload_rejected"
    assert media_status == 415
    assert media["error"]["code"] == "unsupported_media_type"



def test_spatial_artifact_upload_rejects_empty_geometries_and_invalid_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    empty_geometry = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": []},
            "properties": {},
        }],
    }
    valid_geometry = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {},
        }],
    }
    try:
        empty_status, empty_result = post_spatial_artifact(
            base_url, json.dumps(empty_geometry).encode("utf-8")
        )
        crs_status, crs_result = post_spatial_artifact(
            base_url, json.dumps(valid_geometry).encode("utf-8"), crs="not-a-crs"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert empty_status == 422
    assert empty_result["error"]["code"] == "spatial_artifact_upload_rejected"
    assert crs_status == 422
    assert crs_result["error"]["code"] == "spatial_artifact_upload_rejected"


def post_osm_acquisition(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/sources/openstreetmap/acquisitions",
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


def post_osm_way_acquisition(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/sources/openstreetmap/route-ways",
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


def _osm_overpass_response():
    return json.dumps({
        "version": 0.6,
        "generator": "Overpass API",
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {
                "type": "way", "id": 100, "version": 4,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Example Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.80},
                    {"lat": -1.31, "lon": 36.81},
                ],
            },
            {
                "type": "relation", "id": 200,
                "tags": {"type": "restriction", "restriction": "no_left_turn"},
                "members": [{"type": "way", "ref": 100, "role": "from"}],
            },
        ],
    }).encode()


def test_authenticated_osm_acquisition_archives_and_chains_spatial_artifact(tmp_path):
    calls = []

    def transport(endpoint, payload, timeout, user_agent):
        calls.append((endpoint, payload, timeout, user_agent))
        return _osm_overpass_response()

    server, thread, base_url = start_server(tmp_path, osm_transport=transport)
    try:
        status, result = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        roads_ref = result["artifacts"]["roads"]
        execute_status, executed = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": roads_ref["artifact_id"],
                "version": roads_ref["version"],
            },
            "distance": 100,
            "unit": "metres",
        }) if status == 201 else (None, {})
        inspect_status, inspected = get_spatial_artifact_inspection(
            base_url, roads_ref["artifact_id"], roads_ref["version"]
        ) if status == 201 else (None, {})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201, result
    assert result["status"] == "acquired"
    assert len(calls) == 1
    assert calls[0][0] == "https://overpass-api.de/api/interpreter"
    assert "TessellatumFoundry" in calls[0][3]
    assert set(result["artifacts"]) == {"raw", "roads", "restrictions", "manifest"}
    assert result["evidence"]["source"]["record_id"] == "openstreetmap"
    assert result["evidence"]["acquisition"]["record_id"] == result["acquisition"]["acquisition_id"]
    assert result["review"]["status"] == "source_acquired_not_network_approved"
    assert "features" not in result
    assert result["acquisition"]["road_feature_count"] == 1
    assert result["acquisition"]["restriction_relation_count"] == 1
    assert execute_status == 200, executed
    assert executed["status"] == "succeeded"
    assert executed["input_artifact"] == {
        "artifact_id": roads_ref["artifact_id"], "version": roads_ref["version"]
    }
    assert executed["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert inspect_status == 200, inspected
    assert inspected["vector"]["crs"] == {"authority": "EPSG", "code": 4326}
    assert inspected["vector"]["feature_count"] == 1
    assert inspected["vector"]["geometry_types"] == ["LineString"]
    assert inspected["inspection"] == {
        "content_checksum_verified": True, "artifact_modified": False
    }


def test_osm_acquisition_requires_authentication_and_exact_bbox_shape(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    try:
        auth_status, auth_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}},
            token="invalid",
        )
        shape_status, shape_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}, "endpoint": "https://attacker.example"},
        )
        bbox_status, bbox_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 37.3, "north": -1.2}},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert auth_status == 401
    assert auth_result["error"]["code"] == "unauthorized"
    assert shape_status == 400
    assert shape_result["error"]["code"] == "invalid_request"
    assert bbox_status == 422
    assert bbox_result["error"]["code"] == "invalid_acquisition_area"


def test_osm_acquisition_provider_failure_is_not_archived(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: b'{"remark":"query timeout","elements":[]}'
    )
    try:
        status, result = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 502
    assert result["error"]["code"] == "osm_provider_unavailable_or_incomplete"


def test_gazette_reconstruction_consumes_paired_immutable_osm_artifacts(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "pilot-1"},
        "directions": [{
            "direction": "outbound",
            "instructions": [{
                "sequence": 0,
                "instruction_type": "road",
                "source_text": "Example Road",
                "resolution_status": "matched",
                "matches": [{"feature_id": "way/100"}],
            }],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "candidate_needs_review"
    assert result["candidate_geometry"]["type"] == "FeatureCollection"
    assert result["network_source_lineage"]["acquisition_id"] == acquisition["acquisition"]["acquisition_id"]
    assert result["network_source_lineage"]["roads"]["checksum"]
    assert result["network_source_lineage"]["restrictions"]["checksum"]
    assert result["network_source_lineage"]["licence"] == "ODbL-1.0"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 0
    assert result["turn_restriction_diagnostics"]["source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["unresolved_source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["status"] == "source_relations_require_manual_review"
    assert result["geometry_is_operationally_verified"] is False
    assert any("bounding box" in item.lower() for item in result["review_requirements"])


def test_gazette_reconstruction_enforces_resolved_osm_turn_restriction_from_artifacts(tmp_path):
    document = {
        "version": 0.6,
        "generator": "Overpass API",
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {
                "type": "way", "id": 100, "version": 1,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Alpha Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.80},
                    {"lat": -1.30, "lon": 36.81},
                ],
            },
            {
                "type": "way", "id": 101, "version": 1,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Beta Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.81},
                    {"lat": -1.30, "lon": 36.82},
                ],
            },
            {
                "type": "relation", "id": 200,
                "tags": {"type": "restriction", "restriction": "no_straight_on"},
                "members": [
                    {"type": "way", "ref": 100, "role": "from"},
                    {"type": "node", "ref": 300, "role": "via", "lon": 36.81, "lat": -1.30},
                    {"type": "way", "ref": 101, "role": "to"},
                ],
            },
        ],
    }
    server, thread, base_url = start_server(
        tmp_path,
        osm_transport=lambda *_: json.dumps(document).encode("utf-8"),
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "resolved-turn-test"},
        "directions": [{
            "direction": "outbound",
            "instructions": [
                {
                    "sequence": 0, "instruction_type": "road",
                    "source_text": "Alpha Road", "resolution_status": "matched",
                    "matches": [{"feature_id": "way/100"}],
                },
                {
                    "sequence": 1, "instruction_type": "road",
                    "source_text": "Beta Road", "resolution_status": "matched",
                    "matches": [{"feature_id": "way/101"}],
                },
            ],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "no_complete_candidate"
    assert result["directions"][0]["status"] == "blocked_by_turn_restriction"
    assert result["directions"][0]["geometry"] is None
    assert result["directions"][0]["turn_restriction_violations"][0]["source_id"] == "relation/200"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 1
    assert result["turn_restriction_diagnostics"]["source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["unresolved_source_relation_count"] == 0
    assert result["turn_restriction_diagnostics"]["status"] == "evaluated_supplied_records"
    assert result["network_source_lineage"]["roads"]["checksum"]
    assert result["network_source_lineage"]["restrictions"]["checksum"]
    assert result["geometry_is_operationally_verified"] is False


def test_gazette_reconstruction_resolves_unmatched_road_names_from_osm_artifact(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "unmatched-road-test"},
        "directions": [{
            "direction": "outbound",
            "instructions": [{
                "sequence": 0,
                "instruction_type": "road",
                "source_text": "Example Road",
                "normalized_text": "example road",
                "resolution_status": "unresolved",
                "matches": [],
            }],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["road_name_resolution"] == {
        "matched_road_instructions": 1,
        "ambiguous_road_instructions": 0,
        "unresolved_road_instructions": 0,
        "geometry_constructed": False,
    }
    resolved = result["resolved_route_specification"]["directions"][0]["instructions"][0]
    assert resolved["resolution_status"] == "matched"
    assert resolved["matches"][0]["feature_id"] == "way/100"
    assert result["status"] == "candidate_needs_review"
    assert result["geometry_is_operationally_verified"] is False
    assert result["network_source_lineage"]["roads"]["checksum"]


def test_gazette_reconstruction_rejects_mismatched_osm_artifact_acquisitions(tmp_path):
    responses = [_osm_overpass_response(), _osm_overpass_response().replace(b"Example Road", b"Other Road")]
    def transport(*_):
        return responses.pop(0)

    server, thread, base_url = start_server(tmp_path, osm_transport=transport)
    parsed_route = {
        "source": {"publication": "Kenya Gazette", "notice_number": "16879"},
        "route": {"route_id": "pilot-1"},
        "directions": [{"direction": "outbound", "instructions": []}],
    }
    try:
        first_status, first = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        second_status, second = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert first_status == second_status == 201
        bad_status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": first["artifacts"]["roads"]["artifact_id"],
                    "version": first["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": second["artifacts"]["restrictions"]["artifact_id"],
                    "version": second["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert bad_status == 422
    assert result["error"]["code"] == "network_artifact_rejected"
    assert "same OSM acquisition" in result["error"]["message"]


def post_endpoint(base_url, path, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}{path}",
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


def _store_review_test_roads(tmp_path):
    from tessellatum_foundry import LocalFoundry

    foundry = LocalFoundry(tmp_path / "data", network_route_worker=FakeRouteWorker())
    roads = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "way/101",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Main Road"},
            }
        ],
    }
    artifact = foundry.store_artifact(
        artifact_id="test.osm.roads",
        version="1.0.0",
        content=json.dumps(roads, separators=(",", ":")).encode(),
        created_by="test",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        format_name="GeoJSON FeatureCollection",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326}, "geometry_types": ["LineString"]},
        rights={"license_id": "ODbL-1.0", "attribution": "© OpenStreetMap contributors"},
        metadata={"artifact_role": "derived_road_network", "acquisition_id": "test-acquisition-1"},
    )
    return {"artifact_id": artifact["artifact_id"], "version": artifact["version"]}


def test_gazette_review_creation_persists_separate_direction_queues(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road",
        return_text="Unmatched Return Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201
    assert result["status"] == "review_queues_created"
    assert [item["queue"]["direction"] for item in result["directions"]] == ["outbound", "return"]
    outbound, returning = result["directions"]
    assert outbound["queue"]["instructions"][0]["candidates"][0]["source_id"] == "way/101"
    assert outbound["queue"]["instructions"][0]["selected_source_id"] is None
    assert returning["queue"]["instructions"][0]["status"] == "unresolved"
    assert returning["readiness"]["ready_for_network_reconstruction"] is False
    assert all(item["artifact"]["metadata"]["artifact_role"] == "gazette_route_review_queue" for item in result["directions"])


def test_gazette_review_decision_creates_immutable_snapshot_and_readiness(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road, GPO",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        status, created = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
        assert status == 201
        original = created["directions"][0]["artifact"]
        status, decided = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/decisions",
            {
                "queue_artifact": {"artifact_id": original["artifact_id"], "version": original["version"]},
                "instruction_id": "outbound-0000",
                "source_id": "way/101",
                "decision": "select",
                "reviewer": "trusted-user-42",
                "reviewed_at": "2026-12-12T12:00:00Z",
                "rationale": "Checked the Gazette road instruction against the source map.",
            },
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201
    assert decided["status"] == "decision_recorded"
    assert decided["artifact"]["artifact_id"] != original["artifact_id"]
    assert decided["artifact"]["metadata"]["parent_queue_artifact"]["artifact_id"] == original["artifact_id"]
    assert decided["readiness"]["ready_for_network_reconstruction"] is True
    assert decided["readiness"]["route_approval_status"] == "not_approved"
    assert decided["queue"]["instructions"][0]["selected_source_id"] == "way/101"


def test_gazette_review_decision_rejects_forged_candidate_reference(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        _, created = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
        original = created["directions"][0]["artifact"]
        status, result = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/decisions",
            {
                "queue_artifact": {"artifact_id": original["artifact_id"], "version": original["version"]},
                "instruction_id": "outbound-0000",
                "source_id": "way/999",
                "decision": "select",
                "reviewer": "trusted-user-42",
                "reviewed_at": "2026-12-12T12:00:00Z",
                "rationale": "This source feature was not in the candidate set.",
            },
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 422
    assert result["error"]["code"] == "gazette_review_decision_rejected"


def _store_review_test_restrictions(tmp_path):
    from tessellatum_foundry import LocalFoundry

    foundry = LocalFoundry(tmp_path / "data", network_route_worker=FakeRouteWorker())
    document = {"type": "FeatureCollection", "features": []}
    artifact = foundry.store_artifact(
        artifact_id="test.osm.restrictions",
        version="1.0.0",
        content=json.dumps(document, separators=(",", ":")).encode(),
        created_by="test",
        media_type="application/json",
        format_name="OSM turn restriction relations",
        rights={"license_id": "ODbL-1.0", "attribution": "© OpenStreetMap contributors"},
        metadata={
            "artifact_role": "turn_restriction_relations",
            "acquisition_id": "test-acquisition-1",
        },
    )
    return {"artifact_id": artifact["artifact_id"], "version": artifact["version"]}


def test_reviewed_gazette_reconstruction_requires_road_selection_and_stores_candidate(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    restrictions_ref = _store_review_test_restrictions(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
    server, thread, base_url = start_server(tmp_path)
    try:
        status, created = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
        assert status == 201
        queue_artifact = created["directions"][0]["artifact"]
        request = {
            "queue_artifact": {"artifact_id": queue_artifact["artifact_id"], "version": queue_artifact["version"]},
            "network_artifacts": {"roads": roads_ref, "restrictions": restrictions_ref},
        }
        gazetteer = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": "origin-point", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {"name": "Origin"}},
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
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_route_api_rejects_unknown_request_parameters(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post(base_url, {"stops": STOPS, "provider": "choose-me"})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 400
    assert result["error"]["code"] == "invalid_request"


def test_route_api_rejects_oversized_body_before_reading_it(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        request = urllib.request.Request(
            f"{base_url}/v1/network/routes",
            data=b"x",
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
                "Content-Length": str(2 * 1024 * 1024 + 1),
            },
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=5)
            raise AssertionError("Expected oversized request to be rejected.")
        except urllib.error.HTTPError as error:
            assert error.code == 413
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_route_api_health_check_does_not_require_provider_request(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        with urllib.request.urlopen(f"{base_url}/healthz", timeout=5) as response:
            payload = json.loads(response.read())
            assert response.status == 200
            assert payload["status"] == "ok"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def post_design(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/designs/preview",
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


def test_design_preview_assembles_candidate_corridor_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "stops": [{"stop_id": "A"}, {"stop_id": "B"}, {"stop_id": "C"}],
        "links": [
            {"from_stop_id": "A", "to_stop_id": "B", "cost_m": 100},
            {"from_stop_id": "B", "to_stop_id": "C", "cost_m": 200},
        ],
        "terminal_pairs": [{"origin_stop_id": "A", "destination_stop_id": "C"}],
        "required_stop_ids": ["B"],
    }
    try:
        status, result = post_design(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "completed"
    assert result["candidates"][0]["stop_ids"] == ["A", "B", "C"]
    assert result["candidates"][0]["cost_m"] == 300
    assert "network.route" in " ".join(result["limitations"])


def test_design_preview_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_design(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_prepare(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/designs/prepare",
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


def test_network_prepare_endpoint_returns_stop_graph_and_diagnostics(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "road-1",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.8, -1.3], [36.81, -1.3], [36.82, -1.3]],
                },
                "properties": {},
            },
        ],
    }
    stops = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "A", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {}},
            {"type": "Feature", "id": "B", "geometry": {"type": "Point", "coordinates": [36.82, -1.3]}, "properties": {}},
        ],
    }
    try:
        status, result = post_prepare(base_url, {
            "network": network, "stops": stops, "snap_tolerance_m": 50
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "prepared"
    assert result["diagnostics"]["snapped_stop_count"] == 2
    assert len(result["links"]) == 2
    assert result["links"][0]["one_way"] is True


def test_network_prepare_endpoint_rejects_missing_service_token(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_prepare(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_gazette(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/parse",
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


def test_gazette_endpoint_parses_outbound_and_return_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": "1",
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Kikuyu Road–Waithaka, Naivasha Road – Kawangware",
        "return_text": "Race Course –St. Peters, Clavers Church",
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "parsed_needs_review"
    assert [item["direction"] for item in result["directions"]] == ["outbound", "return"]
    assert result["directions"][0]["source_text"] == payload["outbound_text"]


def test_gazette_endpoint_resolves_exact_network_names_and_reports_no_geometry(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "1", "origin": "Kikuyu Town", "destination": "Eastleigh Section 3"},
        "outbound_text": "Kikuyu Road, Unknown Road",
        "network": {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature", "id": "osm-road-1",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Kikuyu Road"},
            }],
        },
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["resolution_summary"]["matched_road_instructions"] == 1
    assert result["resolution_summary"]["unresolved_road_instructions"] == 1
    assert result["resolution_summary"]["geometry_constructed"] is False


def test_gazette_endpoint_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_gazette(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_gazette_reconstruct(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/reconstruct",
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


def test_gazette_reconstruct_endpoint_returns_candidate_geometry_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature", "id": "road-a",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Alpha Road"},
            },
            {
                "type": "Feature", "id": "connector",
                "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                "properties": {},
            },
            {
                "type": "Feature", "id": "road-b",
                "geometry": {"type": "LineString", "coordinates": [[36.82, -1.3], [36.83, -1.3]]},
                "properties": {"name": "Beta Road"},
            },
        ],
    }
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "pilot-1"},
        "directions": [{
            "direction": "outbound",
            "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ],
        }],
    }
    try:
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route, "network": network
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "candidate_needs_review"
    assert result["candidate_geometry"]["features"][0]["geometry"]["type"] == "LineString"
    assert result["source"]["notice_number"] == "16879"
    assert result["candidate_geometry"]["features"][0]["properties"]["gazette_notice_number"] == "16879"
    assert result["geometry_is_operationally_verified"] is False


def test_gazette_reconstruct_endpoint_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_gazette_reconstruct(
            base_url, {"parsed_route": {}, "network": {}}, token="invalid"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_gazette_endpoint_resolves_point_gazetteer_candidates_without_approving_anchors(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": "1", "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Kikuyu Road, Clavers Church",
        "gazetteer": {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature", "id": "terminal-kikuyu",
                "geometry": {"type": "Point", "coordinates": [36.663, -1.245]},
                "properties": {
                    "name": "Kikuyu Town", "aliases": ["Kikuyu"],
                    "source": "terminal-register", "source_version": "2026-01",
                    "licence": "CC-BY-4.0", "feature_type": "terminal",
                },
            }],
        },
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    origin = result["route"]["place_resolution"]["origin"]
    assert origin["status"] == "unique_candidate_needs_review"
    assert origin["matches"][0]["source_id"] == "terminal-kikuyu"
    assert origin["anchor_approved"] is False
    assert result["route"]["place_resolution"]["destination"]["status"] == "unresolved"


def post_gazette_waypoints(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/waypoints/reconstruct",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_gazette_waypoint_graph_endpoint_returns_reviewable_directed_segment(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {"route": {"instruction_anchors": [
            {"sequence": 0, "source_id": "gazette-terminal-a", "coordinates": [36.82, -1.30001],
             "approved": True, "max_snap_distance_m": 20},
            {"sequence": 1, "source_id": "gazette-terminal-b", "coordinates": [36.88, -1.30001],
             "approved": True, "max_snap_distance_m": 20},
        ]}},
        "network": {"type": "FeatureCollection", "features": [{
            "type": "Feature", "id": "road-long",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.9, -1.3]]},
            "properties": {"name": "Long Road"},
        }]},
    }
    try:
        status, result = post_gazette_waypoints(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["status"] == "waypoint_segments_candidate_needs_review"
    assert result["segments"][0]["from_source_id"] == "gazette-terminal-a"
    assert result["segments"][0]["to_source_id"] == "gazette-terminal-b"
    assert result["geometry_is_operationally_verified"] is False


def post_gazette_instruction_waypoints(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/waypoints/instructions/reconstruct",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_gazette_instruction_waypoint_endpoint_enforces_road_stage_order(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {
            "route": {"direction": "outbound", "instruction_anchors": [
                {"sequence": 0, "source_id": "gazette-junction-a",
                 "coordinates": [36.805, -1.30001], "approved": True,
                 "max_snap_distance_m": 20, "road_instruction_sequence": 0},
                {"sequence": 1, "source_id": "gazette-junction-b",
                 "coordinates": [36.825, -1.30001], "approved": True,
                 "max_snap_distance_m": 20, "road_instruction_sequence": 1},
            ]},
            "directions": [{"direction": "outbound", "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ]}],
        },
        "network": {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": "road-a",
             "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
             "properties": {"name": "Alpha Road"}},
            {"type": "Feature", "id": "connector",
             "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
             "properties": {}},
            {"type": "Feature", "id": "road-b",
             "geometry": {"type": "LineString", "coordinates": [[36.82, -1.3], [36.83, -1.3]]},
             "properties": {"name": "Beta Road"}},
        ]},
    }
    try:
        status, result = post_gazette_instruction_waypoints(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["status"] == "ordered_gazette_waypoint_segments_candidate_needs_review"
    segment = result["segments"][0]
    assert segment["road_instruction_sequences"] == [0, 1]
    assert segment["ordered_source_feature_ids"] == ["road-a", "connector", "road-b"]
    assert segment["connector_source_feature_ids"] == ["connector"]


def test_gazette_reconstruction_rejects_a_prohibited_feature_transition(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {
            "route": {"route_id": "turn-restriction-test"},
            "source": {"publication": "Test Gazette"},
            "directions": [{"direction": "outbound", "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ]}],
        },
        "network": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": "road-a",
                 "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                 "properties": {"name": "Alpha Road"}},
                {"type": "Feature", "id": "road-b",
                 "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                 "properties": {"name": "Beta Road"}},
            ],
            "turn_restrictions": [{
                "id": "restriction-1", "from_feature_id": "road-a",
                "via_coordinates": [36.81, -1.3], "to_feature_id": "road-b",
                "restriction": "no_left_turn", "source_id": "osm-relation-123",
            }],
        },
    }
    try:
        status, result = post_gazette_reconstruct(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["directions"][0]["status"] == "blocked_by_turn_restriction"
    assert result["candidate_geometry"]["features"] == []
    assert result["directions"][0]["turn_restriction_violations"][0]["source_id"] == "osm-relation-123"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 1
    assert result["turn_restriction_diagnostics"]["status"] == "evaluated_supplied_records"
    assert result["geometry_is_operationally_verified"] is False


def post_spatial_plan(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/plan",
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


def test_spatial_buffer_plan_api_returns_professional_crs_defaults(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_plan(base_url, {
            "operation": "vector.buffer",
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "planned"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert [step["operation"] for step in result["plan"]["execution_steps"]] == [
        "vector.reproject", "vector.buffer", "vector.reproject"
    ]
    assert result["plan"]["execution_status"] == "planned_not_executed"


def test_spatial_buffer_plan_api_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_spatial_plan(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_buffer_plan_api_rejects_ambiguous_multi_zone_extent(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[35.0, -1.0], [42.0, -1.0]]},
            "properties": {},
        }],
    }
    try:
        status, result = post_spatial_plan(base_url, {
            "operation": "vector.buffer",
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 422
    assert result["error"]["code"] == "spatial_operation_not_plannable"


def post_spatial_artifact(base_url, content, crs="EPSG:32737", token=TOKEN, content_type="application/vnd.tessellatum.spatial-feature-collection+json", extra_headers=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": content_type,
        "X-Foundry-CRS": crs,
    }
    headers.update(extra_headers or {})
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/artifacts",
        data=content,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def post_spatial_execute(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/execute",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_buffer_execute_runs_registered_recipe_and_returns_artifact(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_execute(base_url, {
            "features": features,
            "input_crs": "EPSG:32737",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "succeeded"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert result["result"]["type"] == "FeatureCollection"
    assert result["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert result["result"]["features"][0]["properties"]["name"] == "Nairobi"
    assert result["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert len(result["runs"]) == 1
    assert next(iter(result["runs"].values()))["status"] == "succeeded"
    assert next(iter(result["validation_reports"].values()))["overall_status"] == "passed"


def test_spatial_buffer_execute_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_spatial_execute(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_buffer_execute_reprojects_geographic_input_and_returns_to_source_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-site",
            "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_execute(base_url, {
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "succeeded"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert result["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 4326}
    assert result["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert len(result["runs"]) == 3
    assert all(run["status"] == "succeeded" for run in result["runs"].values())
    assert all(report["overall_status"] == "passed" for report in result["validation_reports"].values())


def test_spatial_operation_discovery_describes_available_and_composed_capabilities(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        with urllib.request.urlopen(f"{base_url}/v1/spatial/operations", timeout=5) as response:
            result = json.loads(response.read())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    operations = {item["operation"]: item for item in result["operations"]}
    assert operations["vector.buffer"]["status"] == "available"
    assert operations["vector.buffer"]["execution"] == "/v1/spatial/operations/execute"
    assert operations["vector.reproject"]["status"] == "available_as_recipe_step"
    assert result["discovery_version"] == "1.1.0"
    assert result["catalog_source"] == "canonical_registered_capability_contracts"
    buffer_contract = operations["vector.buffer"]
    assert buffer_contract["input_ports"][0]["port_id"] == "features"
    assert buffer_contract["parameter_schema"]["required"] == ["distance", "unit"]
    assert buffer_contract["output_ports"][0]["port_id"] == "result"
    assert "Input CRS equals the projected measurement CRS." in buffer_contract["preconditions"]
    assert "Every output geometry is non-empty and valid." in buffer_contract["validation_requirements"]


def get_spatial_execution(base_url, execution_id, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/executions/{urllib.parse.quote(execution_id, safe=':')}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_buffer_can_chain_from_an_immutable_artifact_reference(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        first_status, first = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737",
            "distance": 500, "unit": "metres",
        })
        assert first_status == 200, first
        second_status, second = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": first["artifact"]["artifact_id"],
                "version": first["artifact"]["version"],
            },
            "distance": 250,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert second_status == 200, second
    assert second["status"] == "succeeded"
    assert second["plan"]["input_crs"] == first["artifact"]["spatial"]["crs"]
    assert second["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert second["artifact"]["artifact_id"] != first["artifact"]["artifact_id"]


def test_spatial_buffer_rejects_conflicting_artifact_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {},
        }],
    }
    try:
        first_status, first = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737", "distance": 100,
        })
        assert first_status == 200, first
        status, result = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": first["artifact"]["artifact_id"],
                "version": first["artifact"]["version"],
            },
            "input_crs": "EPSG:4326",
            "distance": 100,
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 422
    assert "conflicts" in result["error"]["message"]


def test_spatial_execution_can_be_retrieved_after_execute_response(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, executed = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737",
            "distance": 500, "unit": "metres",
        })
        assert status == 200, executed
        retrieved_status, retrieved = get_spatial_execution(base_url, executed["execution_id"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert retrieved_status == 200
    assert retrieved["execution_id"] == executed["execution_id"]
    assert retrieved["status"] == "succeeded"
    assert len(retrieved["runs"]) == 1
    assert len(retrieved["validation_reports"]) == 3
    assert len(retrieved["artifacts"]) == 1
    assert retrieved["result"]["features"][0]["properties"]["name"] == "Nairobi"


def test_spatial_execution_retrieval_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_execution(
            base_url, "recipe-execution:00000000-0000-0000-0000-000000000000",
            token="invalid",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_execution_retrieval_returns_not_found_for_unknown_id(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_execution(
            base_url, "recipe-execution:00000000-0000-0000-0000-000000000000"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 404
    assert result["error"]["code"] == "execution_not_found"

def get_spatial_artifact_inspection(base_url, artifact_id, version, token=TOKEN):
    path = f"/v1/spatial/artifacts/{urllib.parse.quote(artifact_id, safe='')}/{urllib.parse.quote(version, safe='')}/inspect"
    request = urllib.request.Request(
        f"{base_url}{path}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_artifact_inspection_returns_summary_without_geometry_payload(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {"name": "Nairobi", "kind": "site"}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320100, 9850100]}, "properties": {"kind": "site"}},
        ],
    }
    try:
        status, executed = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737", "distance": 100,
        })
        assert status == 200, executed
        inspected_status, inspected = get_spatial_artifact_inspection(
            base_url, executed["artifact"]["artifact_id"], executed["artifact"]["version"]
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert inspected_status == 200
    assert inspected["vector"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert inspected["vector"]["feature_count"] == 2
    assert inspected["vector"]["geometry_types"] == ["Polygon"]
    assert inspected["vector"]["bounds"] is not None
    assert inspected["vector"]["null_geometry_count"] == 0
    assert inspected["vector"]["valid_geometry_count"] == 2
    assert inspected["vector"]["invalid_geometry_count"] == 0
    assert inspected["vector"]["property_fields"] == ["kind", "name"]
    assert inspected["inspection"] == {"content_checksum_verified": True, "artifact_modified": False}
    assert "features" not in inspected


def test_spatial_artifact_inspection_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_artifact_inspection(
            base_url, "missing-artifact", "1.0.0", token="invalid"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_artifact_inspection_returns_not_found_for_unknown_version(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_artifact_inspection(
            base_url, "missing-artifact", "1.0.0"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 404
    assert result["error"]["code"] == "artifact_not_found"




def test_spatial_artifact_upload_can_be_chained_into_buffer_execution(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {"name": "Nairobi"}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320100, 9850100]}, "properties": {"name": "Westlands"}},
        ],
    }
    try:
        upload_status, uploaded = post_spatial_artifact(
            base_url, json.dumps(features).encode("utf-8"),
            extra_headers={
                "X-Foundry-Source-URI": "https://example.org/roads.geojson",
                "X-Foundry-License": "ODbL-1.0",
                "X-Foundry-Attribution": "Example mapping contributors",
            },
        )
        assert upload_status == 201, uploaded
        artifact_ref = {
            "artifact_id": uploaded["artifact"]["artifact_id"],
            "version": uploaded["artifact"]["version"],
        }
        execute_status, executed = post_spatial_execute(base_url, {
            "input_artifact": artifact_ref,
            "distance": 250,
            "unit": "metres",
        })
        inspect_status, inspected = get_spatial_artifact_inspection(
            base_url, executed["artifact"]["artifact_id"], executed["artifact"]["version"]
        ) if execute_status == 200 else (None, {})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert uploaded["artifact"]["size_bytes"] > 0
    assert uploaded["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert uploaded["artifact"]["rights"]["license_id"] == "ODbL-1.0"
    assert uploaded["artifact"]["rights"]["attribution"] == "Example mapping contributors"
    assert uploaded["inspection"]["feature_count"] == 2
    assert uploaded["inspection"]["content_checksum_recorded"] is True
    assert execute_status == 200, executed
    assert executed["input_artifact"] == artifact_ref
    assert executed["status"] == "succeeded"
    assert inspect_status == 200
    assert inspected["vector"]["geometry_types"] == ["Polygon"]


def test_spatial_artifact_upload_requires_authentication_and_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = json.dumps({
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {}}],
    }).encode("utf-8")
    try:
        auth_status, auth_result = post_spatial_artifact(base_url, payload, token="invalid")
        crs_status, crs_result = post_spatial_artifact(base_url, payload, crs="")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert auth_status == 401
    assert auth_result["error"]["code"] == "unauthorized"
    assert crs_status == 400
    assert crs_result["error"]["code"] == "missing_crs"


def test_spatial_artifact_upload_rejects_invalid_geojson_and_media_type(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        invalid_status, invalid = post_spatial_artifact(base_url, b'{"type":"FeatureCollection","features":[]}')
        media_status, media = post_spatial_artifact(
            base_url, b"{}", content_type="application/json"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert invalid_status == 422
    assert invalid["error"]["code"] == "spatial_artifact_upload_rejected"
    assert media_status == 415
    assert media["error"]["code"] == "unsupported_media_type"



def test_spatial_artifact_upload_rejects_empty_geometries_and_invalid_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    empty_geometry = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": []},
            "properties": {},
        }],
    }
    valid_geometry = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {},
        }],
    }
    try:
        empty_status, empty_result = post_spatial_artifact(
            base_url, json.dumps(empty_geometry).encode("utf-8")
        )
        crs_status, crs_result = post_spatial_artifact(
            base_url, json.dumps(valid_geometry).encode("utf-8"), crs="not-a-crs"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert empty_status == 422
    assert empty_result["error"]["code"] == "spatial_artifact_upload_rejected"
    assert crs_status == 422
    assert crs_result["error"]["code"] == "spatial_artifact_upload_rejected"


def post_osm_acquisition(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/sources/openstreetmap/acquisitions",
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


def post_osm_way_acquisition(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/sources/openstreetmap/route-ways",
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


def _osm_overpass_response():
    return json.dumps({
        "version": 0.6,
        "generator": "Overpass API",
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {
                "type": "way", "id": 100, "version": 4,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Example Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.80},
                    {"lat": -1.31, "lon": 36.81},
                ],
            },
            {
                "type": "relation", "id": 200,
                "tags": {"type": "restriction", "restriction": "no_left_turn"},
                "members": [{"type": "way", "ref": 100, "role": "from"}],
            },
        ],
    }).encode()


def test_authenticated_osm_acquisition_archives_and_chains_spatial_artifact(tmp_path):
    calls = []

    def transport(endpoint, payload, timeout, user_agent):
        calls.append((endpoint, payload, timeout, user_agent))
        return _osm_overpass_response()

    server, thread, base_url = start_server(tmp_path, osm_transport=transport)
    try:
        status, result = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        roads_ref = result["artifacts"]["roads"]
        execute_status, executed = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": roads_ref["artifact_id"],
                "version": roads_ref["version"],
            },
            "distance": 100,
            "unit": "metres",
        }) if status == 201 else (None, {})
        inspect_status, inspected = get_spatial_artifact_inspection(
            base_url, roads_ref["artifact_id"], roads_ref["version"]
        ) if status == 201 else (None, {})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201, result
    assert result["status"] == "acquired"
    assert len(calls) == 1
    assert calls[0][0] == "https://overpass-api.de/api/interpreter"
    assert "TessellatumFoundry" in calls[0][3]
    assert set(result["artifacts"]) == {"raw", "roads", "restrictions", "manifest"}
    assert result["evidence"]["source"]["record_id"] == "openstreetmap"
    assert result["evidence"]["acquisition"]["record_id"] == result["acquisition"]["acquisition_id"]
    assert result["review"]["status"] == "source_acquired_not_network_approved"
    assert "features" not in result
    assert result["acquisition"]["road_feature_count"] == 1
    assert result["acquisition"]["restriction_relation_count"] == 1
    assert execute_status == 200, executed
    assert executed["status"] == "succeeded"
    assert executed["input_artifact"] == {
        "artifact_id": roads_ref["artifact_id"], "version": roads_ref["version"]
    }
    assert executed["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert inspect_status == 200, inspected
    assert inspected["vector"]["crs"] == {"authority": "EPSG", "code": 4326}
    assert inspected["vector"]["feature_count"] == 1
    assert inspected["vector"]["geometry_types"] == ["LineString"]
    assert inspected["inspection"] == {
        "content_checksum_verified": True, "artifact_modified": False
    }


def test_osm_acquisition_requires_authentication_and_exact_bbox_shape(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    try:
        auth_status, auth_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}},
            token="invalid",
        )
        shape_status, shape_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}, "endpoint": "https://attacker.example"},
        )
        bbox_status, bbox_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 37.3, "north": -1.2}},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert auth_status == 401
    assert auth_result["error"]["code"] == "unauthorized"
    assert shape_status == 400
    assert shape_result["error"]["code"] == "invalid_request"
    assert bbox_status == 422
    assert bbox_result["error"]["code"] == "invalid_acquisition_area"


def test_osm_acquisition_provider_failure_is_not_archived(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: b'{"remark":"query timeout","elements":[]}'
    )
    try:
        status, result = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 502
    assert result["error"]["code"] == "osm_provider_unavailable_or_incomplete"


def test_gazette_reconstruction_consumes_paired_immutable_osm_artifacts(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "pilot-1"},
        "directions": [{
            "direction": "outbound",
            "instructions": [{
                "sequence": 0,
                "instruction_type": "road",
                "source_text": "Example Road",
                "resolution_status": "matched",
                "matches": [{"feature_id": "way/100"}],
            }],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "candidate_needs_review"
    assert result["candidate_geometry"]["type"] == "FeatureCollection"
    assert result["network_source_lineage"]["acquisition_id"] == acquisition["acquisition"]["acquisition_id"]
    assert result["network_source_lineage"]["roads"]["checksum"]
    assert result["network_source_lineage"]["restrictions"]["checksum"]
    assert result["network_source_lineage"]["licence"] == "ODbL-1.0"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 0
    assert result["turn_restriction_diagnostics"]["source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["unresolved_source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["status"] == "source_relations_require_manual_review"
    assert result["geometry_is_operationally_verified"] is False
    assert any("bounding box" in item.lower() for item in result["review_requirements"])


def test_gazette_reconstruction_enforces_resolved_osm_turn_restriction_from_artifacts(tmp_path):
    document = {
        "version": 0.6,
        "generator": "Overpass API",
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {
                "type": "way", "id": 100, "version": 1,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Alpha Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.80},
                    {"lat": -1.30, "lon": 36.81},
                ],
            },
            {
                "type": "way", "id": 101, "version": 1,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Beta Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.81},
                    {"lat": -1.30, "lon": 36.82},
                ],
            },
            {
                "type": "relation", "id": 200,
                "tags": {"type": "restriction", "restriction": "no_straight_on"},
                "members": [
                    {"type": "way", "ref": 100, "role": "from"},
                    {"type": "node", "ref": 300, "role": "via", "lon": 36.81, "lat": -1.30},
                    {"type": "way", "ref": 101, "role": "to"},
                ],
            },
        ],
    }
    server, thread, base_url = start_server(
        tmp_path,
        osm_transport=lambda *_: json.dumps(document).encode("utf-8"),
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "resolved-turn-test"},
        "directions": [{
            "direction": "outbound",
            "instructions": [
                {
                    "sequence": 0, "instruction_type": "road",
                    "source_text": "Alpha Road", "resolution_status": "matched",
                    "matches": [{"feature_id": "way/100"}],
                },
                {
                    "sequence": 1, "instruction_type": "road",
                    "source_text": "Beta Road", "resolution_status": "matched",
                    "matches": [{"feature_id": "way/101"}],
                },
            ],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "no_complete_candidate"
    assert result["directions"][0]["status"] == "blocked_by_turn_restriction"
    assert result["directions"][0]["geometry"] is None
    assert result["directions"][0]["turn_restriction_violations"][0]["source_id"] == "relation/200"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 1
    assert result["turn_restriction_diagnostics"]["source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["unresolved_source_relation_count"] == 0
    assert result["turn_restriction_diagnostics"]["status"] == "evaluated_supplied_records"
    assert result["network_source_lineage"]["roads"]["checksum"]
    assert result["network_source_lineage"]["restrictions"]["checksum"]
    assert result["geometry_is_operationally_verified"] is False


def test_gazette_reconstruction_resolves_unmatched_road_names_from_osm_artifact(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "unmatched-road-test"},
        "directions": [{
            "direction": "outbound",
            "instructions": [{
                "sequence": 0,
                "instruction_type": "road",
                "source_text": "Example Road",
                "normalized_text": "example road",
                "resolution_status": "unresolved",
                "matches": [],
            }],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["road_name_resolution"] == {
        "matched_road_instructions": 1,
        "ambiguous_road_instructions": 0,
        "unresolved_road_instructions": 0,
        "geometry_constructed": False,
    }
    resolved = result["resolved_route_specification"]["directions"][0]["instructions"][0]
    assert resolved["resolution_status"] == "matched"
    assert resolved["matches"][0]["feature_id"] == "way/100"
    assert result["status"] == "candidate_needs_review"
    assert result["geometry_is_operationally_verified"] is False
    assert result["network_source_lineage"]["roads"]["checksum"]


def test_gazette_reconstruction_rejects_mismatched_osm_artifact_acquisitions(tmp_path):
    responses = [_osm_overpass_response(), _osm_overpass_response().replace(b"Example Road", b"Other Road")]
    def transport(*_):
        return responses.pop(0)

    server, thread, base_url = start_server(tmp_path, osm_transport=transport)
    parsed_route = {
        "source": {"publication": "Kenya Gazette", "notice_number": "16879"},
        "route": {"route_id": "pilot-1"},
        "directions": [{"direction": "outbound", "instructions": []}],
    }
    try:
        first_status, first = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        second_status, second = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert first_status == second_status == 201
        bad_status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": first["artifacts"]["roads"]["artifact_id"],
                    "version": first["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": second["artifacts"]["restrictions"]["artifact_id"],
                    "version": second["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert bad_status == 422
    assert result["error"]["code"] == "network_artifact_rejected"
    assert "same OSM acquisition" in result["error"]["message"]


def post_endpoint(base_url, path, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}{path}",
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


def _store_review_test_roads(tmp_path):
    from tessellatum_foundry import LocalFoundry

    foundry = LocalFoundry(tmp_path / "data", network_route_worker=FakeRouteWorker())
    roads = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "way/101",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Main Road"},
            }
        ],
    }
    artifact = foundry.store_artifact(
        artifact_id="test.osm.roads",
        version="1.0.0",
        content=json.dumps(roads, separators=(",", ":")).encode(),
        created_by="test",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        format_name="GeoJSON FeatureCollection",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326}, "geometry_types": ["LineString"]},
        rights={"license_id": "ODbL-1.0", "attribution": "© OpenStreetMap contributors"},
        metadata={"artifact_role": "derived_road_network", "acquisition_id": "test-acquisition-1"},
    )
    return {"artifact_id": artifact["artifact_id"], "version": artifact["version"]}


def test_gazette_review_creation_persists_separate_direction_queues(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road",
        return_text="Unmatched Return Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201
    assert result["status"] == "review_queues_created"
    assert [item["queue"]["direction"] for item in result["directions"]] == ["outbound", "return"]
    outbound, returning = result["directions"]
    assert outbound["queue"]["instructions"][0]["candidates"][0]["source_id"] == "way/101"
    assert outbound["queue"]["instructions"][0]["selected_source_id"] is None
    assert returning["queue"]["instructions"][0]["status"] == "unresolved"
    assert returning["readiness"]["ready_for_network_reconstruction"] is False
    assert all(item["artifact"]["metadata"]["artifact_role"] == "gazette_route_review_queue" for item in result["directions"])


def test_gazette_review_decision_creates_immutable_snapshot_and_readiness(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        status, created = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
        assert status == 201
        original = created["directions"][0]["artifact"]
        status, decided = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/decisions",
            {
                "queue_artifact": {"artifact_id": original["artifact_id"], "version": original["version"]},
                "instruction_id": "outbound-0000",
                "source_id": "way/101",
                "decision": "select",
                "reviewer": "trusted-user-42",
                "reviewed_at": "2026-12-12T12:00:00Z",
                "rationale": "Checked the Gazette road instruction against the source map.",
            },
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201
    assert decided["status"] == "decision_recorded"
    assert decided["artifact"]["artifact_id"] != original["artifact_id"]
    assert decided["artifact"]["metadata"]["parent_queue_artifact"]["artifact_id"] == original["artifact_id"]
    assert decided["readiness"]["ready_for_network_reconstruction"] is True
    assert decided["readiness"]["route_approval_status"] == "not_approved"
    assert decided["queue"]["instructions"][0]["selected_source_id"] == "way/101"


def test_gazette_review_decision_rejects_forged_candidate_reference(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        _, created = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
        original = created["directions"][0]["artifact"]
        status, result = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/decisions",
            {
                "queue_artifact": {"artifact_id": original["artifact_id"], "version": original["version"]},
                "instruction_id": "outbound-0000",
                "source_id": "way/999",
                "decision": "select",
                "reviewer": "trusted-user-42",
                "reviewed_at": "2026-12-12T12:00:00Z",
                "rationale": "This source feature was not in the candidate set.",
            },
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 422
    assert result["error"]["code"] == "gazette_review_decision_rejected"


def _store_review_test_restrictions(tmp_path):
    from tessellatum_foundry import LocalFoundry

    foundry = LocalFoundry(tmp_path / "data", network_route_worker=FakeRouteWorker())
    document = {"type": "FeatureCollection", "features": []}
    artifact = foundry.store_artifact(
        artifact_id="test.osm.restrictions",
        version="1.0.0",
        content=json.dumps(document, separators=(",", ":")).encode(),
        created_by="test",
        media_type="application/json",
        format_name="OSM turn restriction relations",
        rights={"license_id": "ODbL-1.0", "attribution": "© OpenStreetMap contributors"},
        metadata={
            "artifact_role": "turn_restriction_relations",
            "acquisition_id": "test-acquisition-1",
        },
    )
    return {"artifact_id": artifact["artifact_id"], "version": artifact["version"]}


def test_reviewed_gazette_reconstruction_requires_road_selection_and_stores_candidate(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    restrictions_ref = _store_review_test_restrictions(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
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
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_route_api_rejects_unknown_request_parameters(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post(base_url, {"stops": STOPS, "provider": "choose-me"})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 400
    assert result["error"]["code"] == "invalid_request"


def test_route_api_rejects_oversized_body_before_reading_it(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        request = urllib.request.Request(
            f"{base_url}/v1/network/routes",
            data=b"x",
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
                "Content-Length": str(2 * 1024 * 1024 + 1),
            },
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=5)
            raise AssertionError("Expected oversized request to be rejected.")
        except urllib.error.HTTPError as error:
            assert error.code == 413
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_route_api_health_check_does_not_require_provider_request(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        with urllib.request.urlopen(f"{base_url}/healthz", timeout=5) as response:
            payload = json.loads(response.read())
            assert response.status == 200
            assert payload["status"] == "ok"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def post_design(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/designs/preview",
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


def test_design_preview_assembles_candidate_corridor_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "stops": [{"stop_id": "A"}, {"stop_id": "B"}, {"stop_id": "C"}],
        "links": [
            {"from_stop_id": "A", "to_stop_id": "B", "cost_m": 100},
            {"from_stop_id": "B", "to_stop_id": "C", "cost_m": 200},
        ],
        "terminal_pairs": [{"origin_stop_id": "A", "destination_stop_id": "C"}],
        "required_stop_ids": ["B"],
    }
    try:
        status, result = post_design(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "completed"
    assert result["candidates"][0]["stop_ids"] == ["A", "B", "C"]
    assert result["candidates"][0]["cost_m"] == 300
    assert "network.route" in " ".join(result["limitations"])


def test_design_preview_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_design(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_prepare(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/designs/prepare",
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


def test_network_prepare_endpoint_returns_stop_graph_and_diagnostics(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "road-1",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[36.8, -1.3], [36.81, -1.3], [36.82, -1.3]],
                },
                "properties": {},
            },
        ],
    }
    stops = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "A", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {}},
            {"type": "Feature", "id": "B", "geometry": {"type": "Point", "coordinates": [36.82, -1.3]}, "properties": {}},
        ],
    }
    try:
        status, result = post_prepare(base_url, {
            "network": network, "stops": stops, "snap_tolerance_m": 50
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "prepared"
    assert result["diagnostics"]["snapped_stop_count"] == 2
    assert len(result["links"]) == 2
    assert result["links"][0]["one_way"] is True


def test_network_prepare_endpoint_rejects_missing_service_token(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_prepare(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_gazette(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/parse",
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


def test_gazette_endpoint_parses_outbound_and_return_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": "1",
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Kikuyu Road–Waithaka, Naivasha Road – Kawangware",
        "return_text": "Race Course –St. Peters, Clavers Church",
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "parsed_needs_review"
    assert [item["direction"] for item in result["directions"]] == ["outbound", "return"]
    assert result["directions"][0]["source_text"] == payload["outbound_text"]


def test_gazette_endpoint_resolves_exact_network_names_and_reports_no_geometry(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "1", "origin": "Kikuyu Town", "destination": "Eastleigh Section 3"},
        "outbound_text": "Kikuyu Road, Unknown Road",
        "network": {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature", "id": "osm-road-1",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Kikuyu Road"},
            }],
        },
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["resolution_summary"]["matched_road_instructions"] == 1
    assert result["resolution_summary"]["unresolved_road_instructions"] == 1
    assert result["resolution_summary"]["geometry_constructed"] is False


def test_gazette_endpoint_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_gazette(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def post_gazette_reconstruct(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/reconstruct",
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


def test_gazette_reconstruct_endpoint_returns_candidate_geometry_without_provider_call(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    network = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature", "id": "road-a",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Alpha Road"},
            },
            {
                "type": "Feature", "id": "connector",
                "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                "properties": {},
            },
            {
                "type": "Feature", "id": "road-b",
                "geometry": {"type": "LineString", "coordinates": [[36.82, -1.3], [36.83, -1.3]]},
                "properties": {"name": "Beta Road"},
            },
        ],
    }
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "pilot-1"},
        "directions": [{
            "direction": "outbound",
            "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ],
        }],
    }
    try:
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route, "network": network
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "candidate_needs_review"
    assert result["candidate_geometry"]["features"][0]["geometry"]["type"] == "LineString"
    assert result["source"]["notice_number"] == "16879"
    assert result["candidate_geometry"]["features"][0]["properties"]["gazette_notice_number"] == "16879"
    assert result["geometry_is_operationally_verified"] is False


def test_gazette_reconstruct_endpoint_requires_service_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_gazette_reconstruct(
            base_url, {"parsed_route": {}, "network": {}}, token="invalid"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_gazette_endpoint_resolves_point_gazetteer_candidates_without_approving_anchors(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": "1", "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Kikuyu Road, Clavers Church",
        "gazetteer": {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature", "id": "terminal-kikuyu",
                "geometry": {"type": "Point", "coordinates": [36.663, -1.245]},
                "properties": {
                    "name": "Kikuyu Town", "aliases": ["Kikuyu"],
                    "source": "terminal-register", "source_version": "2026-01",
                    "licence": "CC-BY-4.0", "feature_type": "terminal",
                },
            }],
        },
    }
    try:
        status, result = post_gazette(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    origin = result["route"]["place_resolution"]["origin"]
    assert origin["status"] == "unique_candidate_needs_review"
    assert origin["matches"][0]["source_id"] == "terminal-kikuyu"
    assert origin["anchor_approved"] is False
    assert result["route"]["place_resolution"]["destination"]["status"] == "unresolved"


def post_gazette_waypoints(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/waypoints/reconstruct",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_gazette_waypoint_graph_endpoint_returns_reviewable_directed_segment(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {"route": {"instruction_anchors": [
            {"sequence": 0, "source_id": "gazette-terminal-a", "coordinates": [36.82, -1.30001],
             "approved": True, "max_snap_distance_m": 20},
            {"sequence": 1, "source_id": "gazette-terminal-b", "coordinates": [36.88, -1.30001],
             "approved": True, "max_snap_distance_m": 20},
        ]}},
        "network": {"type": "FeatureCollection", "features": [{
            "type": "Feature", "id": "road-long",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.9, -1.3]]},
            "properties": {"name": "Long Road"},
        }]},
    }
    try:
        status, result = post_gazette_waypoints(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["status"] == "waypoint_segments_candidate_needs_review"
    assert result["segments"][0]["from_source_id"] == "gazette-terminal-a"
    assert result["segments"][0]["to_source_id"] == "gazette-terminal-b"
    assert result["geometry_is_operationally_verified"] is False


def post_gazette_instruction_waypoints(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/network/gazette/waypoints/instructions/reconstruct",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_gazette_instruction_waypoint_endpoint_enforces_road_stage_order(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {
            "route": {"direction": "outbound", "instruction_anchors": [
                {"sequence": 0, "source_id": "gazette-junction-a",
                 "coordinates": [36.805, -1.30001], "approved": True,
                 "max_snap_distance_m": 20, "road_instruction_sequence": 0},
                {"sequence": 1, "source_id": "gazette-junction-b",
                 "coordinates": [36.825, -1.30001], "approved": True,
                 "max_snap_distance_m": 20, "road_instruction_sequence": 1},
            ]},
            "directions": [{"direction": "outbound", "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ]}],
        },
        "network": {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": "road-a",
             "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
             "properties": {"name": "Alpha Road"}},
            {"type": "Feature", "id": "connector",
             "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
             "properties": {}},
            {"type": "Feature", "id": "road-b",
             "geometry": {"type": "LineString", "coordinates": [[36.82, -1.3], [36.83, -1.3]]},
             "properties": {"name": "Beta Road"}},
        ]},
    }
    try:
        status, result = post_gazette_instruction_waypoints(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["status"] == "ordered_gazette_waypoint_segments_candidate_needs_review"
    segment = result["segments"][0]
    assert segment["road_instruction_sequences"] == [0, 1]
    assert segment["ordered_source_feature_ids"] == ["road-a", "connector", "road-b"]
    assert segment["connector_source_feature_ids"] == ["connector"]


def test_gazette_reconstruction_rejects_a_prohibited_feature_transition(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = {
        "parsed_route": {
            "route": {"route_id": "turn-restriction-test"},
            "source": {"publication": "Test Gazette"},
            "directions": [{"direction": "outbound", "instructions": [
                {"sequence": 0, "instruction_type": "road", "source_text": "Alpha Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-a"}]},
                {"sequence": 1, "instruction_type": "road", "source_text": "Beta Road",
                 "resolution_status": "matched", "matches": [{"feature_id": "road-b"}]},
            ]}],
        },
        "network": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": "road-a",
                 "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                 "properties": {"name": "Alpha Road"}},
                {"type": "Feature", "id": "road-b",
                 "geometry": {"type": "LineString", "coordinates": [[36.81, -1.3], [36.82, -1.3]]},
                 "properties": {"name": "Beta Road"}},
            ],
            "turn_restrictions": [{
                "id": "restriction-1", "from_feature_id": "road-a",
                "via_coordinates": [36.81, -1.3], "to_feature_id": "road-b",
                "restriction": "no_left_turn", "source_id": "osm-relation-123",
            }],
        },
    }
    try:
        status, result = post_gazette_reconstruct(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 200
    assert result["directions"][0]["status"] == "blocked_by_turn_restriction"
    assert result["candidate_geometry"]["features"] == []
    assert result["directions"][0]["turn_restriction_violations"][0]["source_id"] == "osm-relation-123"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 1
    assert result["turn_restriction_diagnostics"]["status"] == "evaluated_supplied_records"
    assert result["geometry_is_operationally_verified"] is False


def post_spatial_plan(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/plan",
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


def test_spatial_buffer_plan_api_returns_professional_crs_defaults(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_plan(base_url, {
            "operation": "vector.buffer",
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "planned"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert [step["operation"] for step in result["plan"]["execution_steps"]] == [
        "vector.reproject", "vector.buffer", "vector.reproject"
    ]
    assert result["plan"]["execution_status"] == "planned_not_executed"


def test_spatial_buffer_plan_api_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_spatial_plan(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_buffer_plan_api_rejects_ambiguous_multi_zone_extent(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[35.0, -1.0], [42.0, -1.0]]},
            "properties": {},
        }],
    }
    try:
        status, result = post_spatial_plan(base_url, {
            "operation": "vector.buffer",
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 422
    assert result["error"]["code"] == "spatial_operation_not_plannable"


def post_spatial_artifact(base_url, content, crs="EPSG:32737", token=TOKEN, content_type="application/vnd.tessellatum.spatial-feature-collection+json", extra_headers=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": content_type,
        "X-Foundry-CRS": crs,
    }
    headers.update(extra_headers or {})
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/artifacts",
        data=content,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def post_spatial_execute(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/execute",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_buffer_execute_runs_registered_recipe_and_returns_artifact(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_execute(base_url, {
            "features": features,
            "input_crs": "EPSG:32737",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "succeeded"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert result["result"]["type"] == "FeatureCollection"
    assert result["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert result["result"]["features"][0]["properties"]["name"] == "Nairobi"
    assert result["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert len(result["runs"]) == 1
    assert next(iter(result["runs"].values()))["status"] == "succeeded"
    assert next(iter(result["validation_reports"].values()))["overall_status"] == "passed"


def test_spatial_buffer_execute_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_spatial_execute(base_url, {}, token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_buffer_execute_reprojects_geographic_input_and_returns_to_source_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-site",
            "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, result = post_spatial_execute(base_url, {
            "features": features,
            "input_crs": "EPSG:4326",
            "distance": 500,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "succeeded"
    assert result["plan"]["measurement_crs"] == {"authority": "EPSG", "code": 32737}
    assert result["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 4326}
    assert result["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert len(result["runs"]) == 3
    assert all(run["status"] == "succeeded" for run in result["runs"].values())
    assert all(report["overall_status"] == "passed" for report in result["validation_reports"].values())


def test_spatial_operation_discovery_describes_available_and_composed_capabilities(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        with urllib.request.urlopen(f"{base_url}/v1/spatial/operations", timeout=5) as response:
            result = json.loads(response.read())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    operations = {item["operation"]: item for item in result["operations"]}
    assert operations["vector.buffer"]["status"] == "available"
    assert operations["vector.buffer"]["execution"] == "/v1/spatial/operations/execute"
    assert operations["vector.reproject"]["status"] == "available_as_recipe_step"
    assert result["discovery_version"] == "1.1.0"
    assert result["catalog_source"] == "canonical_registered_capability_contracts"
    buffer_contract = operations["vector.buffer"]
    assert buffer_contract["input_ports"][0]["port_id"] == "features"
    assert buffer_contract["parameter_schema"]["required"] == ["distance", "unit"]
    assert buffer_contract["output_ports"][0]["port_id"] == "result"
    assert "Input CRS equals the projected measurement CRS." in buffer_contract["preconditions"]
    assert "Every output geometry is non-empty and valid." in buffer_contract["validation_requirements"]


def get_spatial_execution(base_url, execution_id, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/spatial/operations/executions/{urllib.parse.quote(execution_id, safe=':')}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_buffer_can_chain_from_an_immutable_artifact_reference(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        first_status, first = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737",
            "distance": 500, "unit": "metres",
        })
        assert first_status == 200, first
        second_status, second = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": first["artifact"]["artifact_id"],
                "version": first["artifact"]["version"],
            },
            "distance": 250,
            "unit": "metres",
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert second_status == 200, second
    assert second["status"] == "succeeded"
    assert second["plan"]["input_crs"] == first["artifact"]["spatial"]["crs"]
    assert second["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert second["artifact"]["artifact_id"] != first["artifact"]["artifact_id"]


def test_spatial_buffer_rejects_conflicting_artifact_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {},
        }],
    }
    try:
        first_status, first = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737", "distance": 100,
        })
        assert first_status == 200, first
        status, result = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": first["artifact"]["artifact_id"],
                "version": first["artifact"]["version"],
            },
            "input_crs": "EPSG:4326",
            "distance": 100,
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 422
    assert "conflicts" in result["error"]["message"]


def test_spatial_execution_can_be_retrieved_after_execute_response(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "nairobi-point",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {"name": "Nairobi"},
        }],
    }
    try:
        status, executed = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737",
            "distance": 500, "unit": "metres",
        })
        assert status == 200, executed
        retrieved_status, retrieved = get_spatial_execution(base_url, executed["execution_id"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert retrieved_status == 200
    assert retrieved["execution_id"] == executed["execution_id"]
    assert retrieved["status"] == "succeeded"
    assert len(retrieved["runs"]) == 1
    assert len(retrieved["validation_reports"]) == 3
    assert len(retrieved["artifacts"]) == 1
    assert retrieved["result"]["features"][0]["properties"]["name"] == "Nairobi"


def test_spatial_execution_retrieval_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_execution(
            base_url, "recipe-execution:00000000-0000-0000-0000-000000000000",
            token="invalid",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_execution_retrieval_returns_not_found_for_unknown_id(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_execution(
            base_url, "recipe-execution:00000000-0000-0000-0000-000000000000"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 404
    assert result["error"]["code"] == "execution_not_found"

def get_spatial_artifact_inspection(base_url, artifact_id, version, token=TOKEN):
    path = f"/v1/spatial/artifacts/{urllib.parse.quote(artifact_id, safe='')}/{urllib.parse.quote(version, safe='')}/inspect"
    request = urllib.request.Request(
        f"{base_url}{path}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_spatial_artifact_inspection_returns_summary_without_geometry_payload(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {"name": "Nairobi", "kind": "site"}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320100, 9850100]}, "properties": {"kind": "site"}},
        ],
    }
    try:
        status, executed = post_spatial_execute(base_url, {
            "features": features, "input_crs": "EPSG:32737", "distance": 100,
        })
        assert status == 200, executed
        inspected_status, inspected = get_spatial_artifact_inspection(
            base_url, executed["artifact"]["artifact_id"], executed["artifact"]["version"]
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert inspected_status == 200
    assert inspected["vector"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert inspected["vector"]["feature_count"] == 2
    assert inspected["vector"]["geometry_types"] == ["Polygon"]
    assert inspected["vector"]["bounds"] is not None
    assert inspected["vector"]["null_geometry_count"] == 0
    assert inspected["vector"]["valid_geometry_count"] == 2
    assert inspected["vector"]["invalid_geometry_count"] == 0
    assert inspected["vector"]["property_fields"] == ["kind", "name"]
    assert inspected["inspection"] == {"content_checksum_verified": True, "artifact_modified": False}
    assert "features" not in inspected


def test_spatial_artifact_inspection_requires_authentication(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_artifact_inspection(
            base_url, "missing-artifact", "1.0.0", token="invalid"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_spatial_artifact_inspection_returns_not_found_for_unknown_version(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = get_spatial_artifact_inspection(
            base_url, "missing-artifact", "1.0.0"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert status == 404
    assert result["error"]["code"] == "artifact_not_found"




def test_spatial_artifact_upload_can_be_chained_into_buffer_execution(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    features = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {"name": "Nairobi"}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [320100, 9850100]}, "properties": {"name": "Westlands"}},
        ],
    }
    try:
        upload_status, uploaded = post_spatial_artifact(
            base_url, json.dumps(features).encode("utf-8"),
            extra_headers={
                "X-Foundry-Source-URI": "https://example.org/roads.geojson",
                "X-Foundry-License": "ODbL-1.0",
                "X-Foundry-Attribution": "Example mapping contributors",
            },
        )
        assert upload_status == 201, uploaded
        artifact_ref = {
            "artifact_id": uploaded["artifact"]["artifact_id"],
            "version": uploaded["artifact"]["version"],
        }
        execute_status, executed = post_spatial_execute(base_url, {
            "input_artifact": artifact_ref,
            "distance": 250,
            "unit": "metres",
        })
        inspect_status, inspected = get_spatial_artifact_inspection(
            base_url, executed["artifact"]["artifact_id"], executed["artifact"]["version"]
        ) if execute_status == 200 else (None, {})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert uploaded["artifact"]["size_bytes"] > 0
    assert uploaded["artifact"]["spatial"]["crs"] == {"authority": "EPSG", "code": 32737}
    assert uploaded["artifact"]["rights"]["license_id"] == "ODbL-1.0"
    assert uploaded["artifact"]["rights"]["attribution"] == "Example mapping contributors"
    assert uploaded["inspection"]["feature_count"] == 2
    assert uploaded["inspection"]["content_checksum_recorded"] is True
    assert execute_status == 200, executed
    assert executed["input_artifact"] == artifact_ref
    assert executed["status"] == "succeeded"
    assert inspect_status == 200
    assert inspected["vector"]["geometry_types"] == ["Polygon"]


def test_spatial_artifact_upload_requires_authentication_and_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    payload = json.dumps({
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [320000, 9850000]}, "properties": {}}],
    }).encode("utf-8")
    try:
        auth_status, auth_result = post_spatial_artifact(base_url, payload, token="invalid")
        crs_status, crs_result = post_spatial_artifact(base_url, payload, crs="")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert auth_status == 401
    assert auth_result["error"]["code"] == "unauthorized"
    assert crs_status == 400
    assert crs_result["error"]["code"] == "missing_crs"


def test_spatial_artifact_upload_rejects_invalid_geojson_and_media_type(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    try:
        invalid_status, invalid = post_spatial_artifact(base_url, b'{"type":"FeatureCollection","features":[]}')
        media_status, media = post_spatial_artifact(
            base_url, b"{}", content_type="application/json"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert invalid_status == 422
    assert invalid["error"]["code"] == "spatial_artifact_upload_rejected"
    assert media_status == 415
    assert media["error"]["code"] == "unsupported_media_type"



def test_spatial_artifact_upload_rejects_empty_geometries_and_invalid_crs(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    empty_geometry = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": []},
            "properties": {},
        }],
    }
    valid_geometry = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [320000, 9850000]},
            "properties": {},
        }],
    }
    try:
        empty_status, empty_result = post_spatial_artifact(
            base_url, json.dumps(empty_geometry).encode("utf-8")
        )
        crs_status, crs_result = post_spatial_artifact(
            base_url, json.dumps(valid_geometry).encode("utf-8"), crs="not-a-crs"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert empty_status == 422
    assert empty_result["error"]["code"] == "spatial_artifact_upload_rejected"
    assert crs_status == 422
    assert crs_result["error"]["code"] == "spatial_artifact_upload_rejected"


def post_osm_acquisition(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/sources/openstreetmap/acquisitions",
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


def post_osm_way_acquisition(base_url, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/sources/openstreetmap/route-ways",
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


def _osm_overpass_response():
    return json.dumps({
        "version": 0.6,
        "generator": "Overpass API",
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {
                "type": "way", "id": 100, "version": 4,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Example Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.80},
                    {"lat": -1.31, "lon": 36.81},
                ],
            },
            {
                "type": "relation", "id": 200,
                "tags": {"type": "restriction", "restriction": "no_left_turn"},
                "members": [{"type": "way", "ref": 100, "role": "from"}],
            },
        ],
    }).encode()


def test_authenticated_osm_acquisition_archives_and_chains_spatial_artifact(tmp_path):
    calls = []

    def transport(endpoint, payload, timeout, user_agent):
        calls.append((endpoint, payload, timeout, user_agent))
        return _osm_overpass_response()

    server, thread, base_url = start_server(tmp_path, osm_transport=transport)
    try:
        status, result = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        roads_ref = result["artifacts"]["roads"]
        execute_status, executed = post_spatial_execute(base_url, {
            "input_artifact": {
                "artifact_id": roads_ref["artifact_id"],
                "version": roads_ref["version"],
            },
            "distance": 100,
            "unit": "metres",
        }) if status == 201 else (None, {})
        inspect_status, inspected = get_spatial_artifact_inspection(
            base_url, roads_ref["artifact_id"], roads_ref["version"]
        ) if status == 201 else (None, {})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201, result
    assert result["status"] == "acquired"
    assert len(calls) == 1
    assert calls[0][0] == "https://overpass-api.de/api/interpreter"
    assert "TessellatumFoundry" in calls[0][3]
    assert set(result["artifacts"]) == {"raw", "roads", "restrictions", "manifest"}
    assert result["evidence"]["source"]["record_id"] == "openstreetmap"
    assert result["evidence"]["acquisition"]["record_id"] == result["acquisition"]["acquisition_id"]
    assert result["review"]["status"] == "source_acquired_not_network_approved"
    assert "features" not in result
    assert result["acquisition"]["road_feature_count"] == 1
    assert result["acquisition"]["restriction_relation_count"] == 1
    assert execute_status == 200, executed
    assert executed["status"] == "succeeded"
    assert executed["input_artifact"] == {
        "artifact_id": roads_ref["artifact_id"], "version": roads_ref["version"]
    }
    assert executed["result"]["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert inspect_status == 200, inspected
    assert inspected["vector"]["crs"] == {"authority": "EPSG", "code": 4326}
    assert inspected["vector"]["feature_count"] == 1
    assert inspected["vector"]["geometry_types"] == ["LineString"]
    assert inspected["inspection"] == {
        "content_checksum_verified": True, "artifact_modified": False
    }


def test_osm_acquisition_requires_authentication_and_exact_bbox_shape(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    try:
        auth_status, auth_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}},
            token="invalid",
        )
        shape_status, shape_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}, "endpoint": "https://attacker.example"},
        )
        bbox_status, bbox_result = post_osm_acquisition(
            base_url, {"bbox": {"west": 36.7, "south": -1.4, "east": 37.3, "north": -1.2}},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert auth_status == 401
    assert auth_result["error"]["code"] == "unauthorized"
    assert shape_status == 400
    assert shape_result["error"]["code"] == "invalid_request"
    assert bbox_status == 422
    assert bbox_result["error"]["code"] == "invalid_acquisition_area"


def test_osm_acquisition_provider_failure_is_not_archived(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: b'{"remark":"query timeout","elements":[]}'
    )
    try:
        status, result = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 502
    assert result["error"]["code"] == "osm_provider_unavailable_or_incomplete"


def test_gazette_reconstruction_consumes_paired_immutable_osm_artifacts(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "pilot-1"},
        "directions": [{
            "direction": "outbound",
            "instructions": [{
                "sequence": 0,
                "instruction_type": "road",
                "source_text": "Example Road",
                "resolution_status": "matched",
                "matches": [{"feature_id": "way/100"}],
            }],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "candidate_needs_review"
    assert result["candidate_geometry"]["type"] == "FeatureCollection"
    assert result["network_source_lineage"]["acquisition_id"] == acquisition["acquisition"]["acquisition_id"]
    assert result["network_source_lineage"]["roads"]["checksum"]
    assert result["network_source_lineage"]["restrictions"]["checksum"]
    assert result["network_source_lineage"]["licence"] == "ODbL-1.0"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 0
    assert result["turn_restriction_diagnostics"]["source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["unresolved_source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["status"] == "source_relations_require_manual_review"
    assert result["geometry_is_operationally_verified"] is False
    assert any("bounding box" in item.lower() for item in result["review_requirements"])


def test_gazette_reconstruction_enforces_resolved_osm_turn_restriction_from_artifacts(tmp_path):
    document = {
        "version": 0.6,
        "generator": "Overpass API",
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {
                "type": "way", "id": 100, "version": 1,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Alpha Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.80},
                    {"lat": -1.30, "lon": 36.81},
                ],
            },
            {
                "type": "way", "id": 101, "version": 1,
                "timestamp": "2026-12-12T09:00:00Z",
                "tags": {"highway": "primary", "name": "Beta Road"},
                "geometry": [
                    {"lat": -1.30, "lon": 36.81},
                    {"lat": -1.30, "lon": 36.82},
                ],
            },
            {
                "type": "relation", "id": 200,
                "tags": {"type": "restriction", "restriction": "no_straight_on"},
                "members": [
                    {"type": "way", "ref": 100, "role": "from"},
                    {"type": "node", "ref": 300, "role": "via", "lon": 36.81, "lat": -1.30},
                    {"type": "way", "ref": 101, "role": "to"},
                ],
            },
        ],
    }
    server, thread, base_url = start_server(
        tmp_path,
        osm_transport=lambda *_: json.dumps(document).encode("utf-8"),
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "resolved-turn-test"},
        "directions": [{
            "direction": "outbound",
            "instructions": [
                {
                    "sequence": 0, "instruction_type": "road",
                    "source_text": "Alpha Road", "resolution_status": "matched",
                    "matches": [{"feature_id": "way/100"}],
                },
                {
                    "sequence": 1, "instruction_type": "road",
                    "source_text": "Beta Road", "resolution_status": "matched",
                    "matches": [{"feature_id": "way/101"}],
                },
            ],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["status"] == "no_complete_candidate"
    assert result["directions"][0]["status"] == "blocked_by_turn_restriction"
    assert result["directions"][0]["geometry"] is None
    assert result["directions"][0]["turn_restriction_violations"][0]["source_id"] == "relation/200"
    assert result["turn_restriction_diagnostics"]["restriction_record_count"] == 1
    assert result["turn_restriction_diagnostics"]["source_relation_count"] == 1
    assert result["turn_restriction_diagnostics"]["unresolved_source_relation_count"] == 0
    assert result["turn_restriction_diagnostics"]["status"] == "evaluated_supplied_records"
    assert result["network_source_lineage"]["roads"]["checksum"]
    assert result["network_source_lineage"]["restrictions"]["checksum"]
    assert result["geometry_is_operationally_verified"] is False


def test_gazette_reconstruction_resolves_unmatched_road_names_from_osm_artifact(tmp_path):
    server, thread, base_url = start_server(
        tmp_path, osm_transport=lambda *_: _osm_overpass_response()
    )
    parsed_route = {
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {"route_id": "unmatched-road-test"},
        "directions": [{
            "direction": "outbound",
            "instructions": [{
                "sequence": 0,
                "instruction_type": "road",
                "source_text": "Example Road",
                "normalized_text": "example road",
                "resolution_status": "unresolved",
                "matches": [],
            }],
        }],
    }
    try:
        acquisition_status, acquisition = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert acquisition_status == 201, acquisition
        status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": acquisition["artifacts"]["roads"]["artifact_id"],
                    "version": acquisition["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": acquisition["artifacts"]["restrictions"]["artifact_id"],
                    "version": acquisition["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200, result
    assert result["road_name_resolution"] == {
        "matched_road_instructions": 1,
        "ambiguous_road_instructions": 0,
        "unresolved_road_instructions": 0,
        "geometry_constructed": False,
    }
    resolved = result["resolved_route_specification"]["directions"][0]["instructions"][0]
    assert resolved["resolution_status"] == "matched"
    assert resolved["matches"][0]["feature_id"] == "way/100"
    assert result["status"] == "candidate_needs_review"
    assert result["geometry_is_operationally_verified"] is False
    assert result["network_source_lineage"]["roads"]["checksum"]


def test_gazette_reconstruction_rejects_mismatched_osm_artifact_acquisitions(tmp_path):
    responses = [_osm_overpass_response(), _osm_overpass_response().replace(b"Example Road", b"Other Road")]
    def transport(*_):
        return responses.pop(0)

    server, thread, base_url = start_server(tmp_path, osm_transport=transport)
    parsed_route = {
        "source": {"publication": "Kenya Gazette", "notice_number": "16879"},
        "route": {"route_id": "pilot-1"},
        "directions": [{"direction": "outbound", "instructions": []}],
    }
    try:
        first_status, first = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        second_status, second = post_osm_acquisition(base_url, {
            "bbox": {"west": 36.7, "south": -1.4, "east": 36.9, "north": -1.2}
        })
        assert first_status == second_status == 201
        bad_status, result = post_gazette_reconstruct(base_url, {
            "parsed_route": parsed_route,
            "network_artifacts": {
                "roads": {
                    "artifact_id": first["artifacts"]["roads"]["artifact_id"],
                    "version": first["artifacts"]["roads"]["version"],
                },
                "restrictions": {
                    "artifact_id": second["artifacts"]["restrictions"]["artifact_id"],
                    "version": second["artifacts"]["restrictions"]["version"],
                },
            },
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert bad_status == 422
    assert result["error"]["code"] == "network_artifact_rejected"
    assert "same OSM acquisition" in result["error"]["message"]


def post_endpoint(base_url, path, payload, token=TOKEN):
    request = urllib.request.Request(
        f"{base_url}{path}",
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


def _store_review_test_roads(tmp_path):
    from tessellatum_foundry import LocalFoundry

    foundry = LocalFoundry(tmp_path / "data", network_route_worker=FakeRouteWorker())
    roads = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "way/101",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
                "properties": {"name": "Main Road"},
            }
        ],
    }
    artifact = foundry.store_artifact(
        artifact_id="test.osm.roads",
        version="1.0.0",
        content=json.dumps(roads, separators=(",", ":")).encode(),
        created_by="test",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        format_name="GeoJSON FeatureCollection",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326}, "geometry_types": ["LineString"]},
        rights={"license_id": "ODbL-1.0", "attribution": "© OpenStreetMap contributors"},
        metadata={"artifact_role": "derived_road_network", "acquisition_id": "test-acquisition-1"},
    )
    return {"artifact_id": artifact["artifact_id"], "version": artifact["version"]}


def test_gazette_review_creation_persists_separate_direction_queues(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road",
        return_text="Unmatched Return Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        status, result = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201
    assert result["status"] == "review_queues_created"
    assert [item["queue"]["direction"] for item in result["directions"]] == ["outbound", "return"]
    outbound, returning = result["directions"]
    assert outbound["queue"]["instructions"][0]["candidates"][0]["source_id"] == "way/101"
    assert outbound["queue"]["instructions"][0]["selected_source_id"] is None
    assert returning["queue"]["instructions"][0]["status"] == "unresolved"
    assert returning["readiness"]["ready_for_network_reconstruction"] is False
    assert all(item["artifact"]["metadata"]["artifact_role"] == "gazette_route_review_queue" for item in result["directions"])


def test_gazette_review_decision_creates_immutable_snapshot_and_readiness(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road, GPO",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        status, created = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
        assert status == 201
        original = created["directions"][0]["artifact"]
        status, decided = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/decisions",
            {
                "queue_artifact": {"artifact_id": original["artifact_id"], "version": original["version"]},
                "instruction_id": "outbound-0000",
                "source_id": "way/101",
                "decision": "select",
                "reviewer": "trusted-user-42",
                "reviewed_at": "2026-12-12T12:00:00Z",
                "rationale": "Checked the Gazette road instruction against the source map.",
            },
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201
    assert decided["status"] == "decision_recorded"
    assert decided["artifact"]["artifact_id"] != original["artifact_id"]
    assert decided["artifact"]["metadata"]["parent_queue_artifact"]["artifact_id"] == original["artifact_id"]
    assert decided["readiness"]["ready_for_network_reconstruction"] is True
    assert decided["readiness"]["route_approval_status"] == "not_approved"
    assert decided["queue"]["instructions"][0]["selected_source_id"] == "way/101"


def test_gazette_review_decision_rejects_forged_candidate_reference(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        _, created = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
        original = created["directions"][0]["artifact"]
        status, result = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/decisions",
            {
                "queue_artifact": {"artifact_id": original["artifact_id"], "version": original["version"]},
                "instruction_id": "outbound-0000",
                "source_id": "way/999",
                "decision": "select",
                "reviewer": "trusted-user-42",
                "reviewed_at": "2026-12-12T12:00:00Z",
                "rationale": "This source feature was not in the candidate set.",
            },
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 422
    assert result["error"]["code"] == "gazette_review_decision_rejected"


def _store_review_test_restrictions(tmp_path):
    from tessellatum_foundry import LocalFoundry

    foundry = LocalFoundry(tmp_path / "data", network_route_worker=FakeRouteWorker())
    document = {"type": "FeatureCollection", "features": []}
    artifact = foundry.store_artifact(
        artifact_id="test.osm.restrictions",
        version="1.0.0",
        content=json.dumps(document, separators=(",", ":")).encode(),
        created_by="test",
        media_type="application/json",
        format_name="OSM turn restriction relations",
        rights={"license_id": "ODbL-1.0", "attribution": "© OpenStreetMap contributors"},
        metadata={
            "artifact_role": "turn_restriction_relations",
            "acquisition_id": "test-acquisition-1",
        },
    )
    return {"artifact_id": artifact["artifact_id"], "version": artifact["version"]}


def test_reviewed_gazette_reconstruction_requires_road_selection_and_stores_candidate(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    roads_ref = _store_review_test_roads(tmp_path)
    restrictions_ref = _store_review_test_restrictions(tmp_path)
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
    server, thread, base_url = start_server(tmp_path)
    try:
        status, created = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/create",
            {"parsed_route": parsed, "roads_artifact": roads_ref},
        )
        assert status == 201
        queue_artifact = created["directions"][0]["artifact"]
        request = {
            "queue_artifact": {"artifact_id": queue_artifact["artifact_id"], "version": queue_artifact["version"]},
            "network_artifacts": {"roads": roads_ref, "restrictions": restrictions_ref},
        }
        gazetteer = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": "origin-point", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {"name": "Origin"}},
        upload_status, uploaded = post_spatial_artifact(
            base_url, json.dumps(gazetteer).encode(), crs="EPSG:4326",
            extra_headers={
                "X-Foundry-Artifact-Role": "place_gazetteer",
                "X-Foundry-Source-URI": "https://example.org/test-places.geojson",
                "X-Foundry-License": "CC-BY-4.0",
                "X-Foundry-Attribution": "Test place gazetteer",
            },
        )
        assert upload_status == 201, uploaded
        place_status, place_created = post_endpoint(
            base_url, "/v1/network/gazette/places/reviews/create",
            {"parsed_route": parsed, "gazetteer_artifact": {
                "artifact_id": uploaded["artifact"]["artifact_id"],
                "version": uploaded["artifact"]["version"],
            }},
        )
        assert place_status == 201, place_created
        place_ref = {
            "artifact_id": place_created["artifact"]["artifact_id"],
            "version": place_created["artifact"]["version"],
        }
        for entry_id, source_id in (("terminal-origin", "origin-point"), ("terminal-destination", "destination-point")):
            for decision in ("select", "approve_anchor"):
                place_status, place_decision = post_endpoint(
                    base_url, "/v1/network/gazette/places/reviews/decisions",
                    {
                        "queue_artifact": place_ref, "entry_id": entry_id,
                        "source_id": source_id, "decision": decision,
                        "reviewer": "trusted-user-42",
                        "reviewed_at": "2026-12-13T12:00:00Z",
                        "rationale": "Test analyst confirmed terminal identity and anchor suitability.",
                        "max_snap_distance_m": 40,
                    },
                )
                assert place_status == 201, place_decision
                place_ref = {
                    "artifact_id": place_decision["artifact"]["artifact_id"],
                    "version": place_decision["artifact"]["version"],
                }
        for decision in ("select", "approve_anchor"):
            place_status, place_decision = post_endpoint(
                base_url, "/v1/network/gazette/places/reviews/decisions",
                {
                    "queue_artifact": place_ref, "entry_id": "outbound-0001",
                    "source_id": "gpo-point", "decision": decision,
                    "reviewer": "trusted-user-42",
                    "reviewed_at": "2026-12-13T12:10:00Z",
                    "rationale": "Test analyst confirmed the Gazette landmark and approved its route anchor.",
                    "max_snap_distance_m": 25,
                },
            )
            assert place_status == 201, place_decision
            place_ref = {
                "artifact_id": place_decision["artifact"]["artifact_id"],
                "version": place_decision["artifact"]["version"],
            }
        assert place_decision["queue"]["geometry_constraint_status"] == "approved_terminal_and_intermediate"
        request["place_review_artifact"] = place_ref
        status, blocked = post_endpoint(base_url, "/v1/network/gazette/reviews/reconstruct", request)
        assert status == 409
        assert blocked["error"]["code"] == "review_incomplete"

        status, decided = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/decisions",
            {
                "queue_artifact": request["queue_artifact"],
                "instruction_id": "outbound-0000",
                "source_id": "way/101",
                "decision": "select",
                "reviewer": "trusted-user-42",
                "reviewed_at": "2026-12-12T12:00:00Z",
                "rationale": "Exact Gazette road instruction checked against source mapping.",
            },
        )
        assert status == 201
        request["queue_artifact"] = {
            "artifact_id": decided["artifact"]["artifact_id"],
            "version": decided["artifact"]["version"],
        }
        status, result = post_endpoint(base_url, "/v1/network/gazette/reviews/reconstruct", request)
        assert status == 200
        candidate_ref = result["candidate_geometry_artifact"]
        validation_status, validation = post_endpoint(
            base_url,
            "/v1/network/gazette/reviews/validate",
            {"candidate_artifact": {"artifact_id": candidate_ref["artifact_id"], "version": candidate_ref["version"]}},
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 200
    assert result["status"] == "candidate_needs_review"
    assert result["directions"][0]["status"] == "connected_road_sequence_candidate_needs_review"
    assert result["candidate_geometry"]["type"] == "FeatureCollection"
    assert result["candidate_geometry_artifact"]["metadata"]["artifact_role"] == "gazette_route_candidate_geometry"
    assert result["candidate_geometry_artifact"]["metadata"]["route_approval_status"] == "not_approved"
    assert result["review_queue_lineage"]["artifact_id"] == decided["artifact"]["artifact_id"]
    assert result["network_source_lineage"]["roads"]["checksum"]
    assert result["network_source_lineage"]["restrictions"]["checksum"]
    assert result["place_anchor_constraints"]["constraint_scope"] == "origin_destination_and_ordered_intermediate_instructions"
    assert result["directions"][0]["terminal_anchors"]["used"] is True
    assert result["directions"][0]["intermediate_place_anchors"][0]["source_id"] == "gpo-point"
    assert result["directions"][0]["intermediate_place_anchors"][0]["snap_diagnostic"]["status"] == "snapped"
    assert result["completeness_status"] == "all_instruction_types_resolved_before_network_validation"
    assert result["review_readiness"]["resolved_non_road_instruction_ids"] == ["outbound-0001"]
    assert result["candidate_geometry_artifact"]["metadata"]["place_anchor_constraints"]["checksum"]


def test_review_queue_keeps_landmarks_out_of_road_edge_selection_gate():
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route, resolve_road_names
    from tessellatum_foundry.planning.route_review import build_direction_review_queues, route_review_readiness

    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-TEST", "origin": "Origin", "destination": "Destination"},
        outbound_text="Main Road, GPO",
    )
    network = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "way/101",
            "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.81, -1.3]]},
            "properties": {"name": "Main Road"},
        }],
    }
    resolved = resolve_road_names(parsed, network)
    queue = build_direction_review_queues(resolved)[0]
    assert len(queue["instructions"]) == 1
    assert len(queue["non_road_instructions"]) == 1
    readiness = route_review_readiness(queue)
    assert readiness["ready_for_network_reconstruction"] is False
    assert readiness["ready_for_complete_route"] is False
    assert readiness["unresolved_non_road_instruction_ids"] == ["outbound-0001"]


def test_route_scoped_osm_way_acquisition_archives_only_requested_ids(tmp_path):
    calls = []

    def transport(endpoint, payload, timeout, user_agent):
        from urllib.parse import parse_qs
        calls.append(parse_qs(payload.decode())["data"][0])
        return _osm_overpass_response()

    server, thread, base_url = start_server(tmp_path, osm_transport=transport)
    try:
        status, result = post_osm_way_acquisition(base_url, {"osm_way_ids": [100, 200]})
        invalid_status, invalid = post_osm_way_acquisition(
            base_url, {"osm_way_ids": [0]}
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201, result
    assert "way(id:100,200)" in calls[0]
    assert "rel(bw.routeways)" in calls[0]
    assert "way(r.restrictions)" in calls[0]
    assert result["acquisition"]["requested_osm_way_ids"] == [100, 200]
    assert result["acquisition"]["missing_osm_way_ids"] == [200]
    assert result["review"]["status"] == "route_scoped_source_acquired_not_network_approved"
    assert invalid_status == 422
    assert invalid["error"]["code"] == "invalid_osm_way_ids"


def test_gazette_place_review_upload_queue_and_immutable_decision(tmp_path):
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    gazetteer = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "place-origin-1", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]},
             "properties": {"name": "Kikuyu Town", "source": "Example gazetteer", "licence": "CC-BY-4.0"}},
            {"type": "Feature", "id": "place-destination-1", "geometry": {"type": "Point", "coordinates": [36.9, -1.2]},
             "properties": {"name": "Eastleigh Section 3", "source": "Example gazetteer", "licence": "CC-BY-4.0"}},
        ],
    }
    parsed = parse_gazette_route(
        source={"publication": "Kenya Gazette", "notice_number": "16879", "publication_date": "2024-12-20"},
        route={"route_id": "GN16879-PLACE-TEST", "origin": "Kikuyu Town", "destination": "Eastleigh Section 3"},
        outbound_text="Main Road",
    )
    server, thread, base_url = start_server(tmp_path)
    try:
        upload_status, uploaded = post_spatial_artifact(
            base_url, json.dumps(gazetteer).encode("utf-8"), crs="EPSG:4326",
            extra_headers={
                "X-Foundry-Artifact-Role": "place_gazetteer",
                "X-Foundry-Source-URI": "https://example.org/places.geojson",
                "X-Foundry-License": "CC-BY-4.0",
                "X-Foundry-Attribution": "Example gazetteer contributors",
            },
        )
        assert upload_status == 201, uploaded
        assert uploaded["artifact"]["metadata"]["artifact_role"] == "place_gazetteer"
        ref = {"artifact_id": uploaded["artifact"]["artifact_id"], "version": uploaded["artifact"]["version"]}
        create_status, created = post_endpoint(
            base_url, "/v1/network/gazette/places/reviews/create",
            {"parsed_route": parsed, "gazetteer_artifact": ref},
        )
        assert create_status == 201, created
        assert created["queue"]["entries"][0]["candidates"][0]["source_id"] == "place-origin-1"
        assert created["readiness"]["ready_for_geometry_constraints"] is False
        original = created["artifact"]
        decision_status, decision = post_endpoint(
            base_url, "/v1/network/gazette/places/reviews/decisions",
            {
                "queue_artifact": {"artifact_id": original["artifact_id"], "version": original["version"]},
                "entry_id": "terminal-origin", "source_id": "place-origin-1",
                "decision": "select", "reviewer": "trusted-test-reviewer",
                "reviewed_at": "2026-12-13T10:00:00Z", "rationale": "Verified against the Gazette place reference.",
            },
        )
        assert decision_status == 201, decision
        selected_ref = {
            "artifact_id": decision["artifact"]["artifact_id"],
            "version": decision["artifact"]["version"],
        }
        approval_status, approval = post_endpoint(
            base_url, "/v1/network/gazette/places/reviews/decisions",
            {
                "queue_artifact": selected_ref, "entry_id": "terminal-origin",
                "source_id": "place-origin-1", "decision": "approve_anchor",
                "reviewer": "trusted-test-reviewer",
                "reviewed_at": "2026-12-13T10:05:00Z",
                "rationale": "Terminal location is suitable as an explicit route anchor.",
                "max_snap_distance_m": 40,
            },
        )
        assert approval_status == 201, approval
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert decision["artifact"]["artifact_id"] != original["artifact_id"]
    assert decision["artifact"]["metadata"]["parent_queue_artifact"]["artifact_id"] == original["artifact_id"]
    assert decision["readiness"]["ready_for_geometry_constraints"] is False
    assert decision["readiness"]["route_approval_status"] == "not_approved"
    assert approval["readiness"]["approved_anchor_entry_ids"] == ["terminal-origin"]
    assert approval["queue"]["entries"][0]["candidates"][0]["max_snap_distance_m"] == 40.0
    assert approval["artifact"]["metadata"]["parent_queue_artifact"]["artifact_id"] == decision["artifact"]["artifact_id"]


def test_place_gazetteer_upload_enforces_rights_wgs84_and_point_identity(tmp_path):
    server, thread, base_url = start_server(tmp_path)
    feature = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": "p1", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]},
         "properties": {"name": "Kikuyu Town"}}
    ]}
    headers = {
        "X-Foundry-Artifact-Role": "place_gazetteer",
        "X-Foundry-Source-URI": "https://example.org/places.geojson",
        "X-Foundry-License": "CC-BY-4.0",
        "X-Foundry-Attribution": "Example contributors",
    }
    try:
        no_rights_status, no_rights = post_spatial_artifact(
            base_url, json.dumps(feature).encode(), crs="EPSG:4326",
            extra_headers={"X-Foundry-Artifact-Role": "place_gazetteer"},
        )
        wrong_crs_status, wrong_crs = post_spatial_artifact(
            base_url, json.dumps(feature).encode(), crs="EPSG:32737", extra_headers=headers,
        )
        invalid = json.loads(json.dumps(feature))
        invalid["features"][0]["geometry"] = {"type": "LineString", "coordinates": [[36.8, -1.3], [36.9, -1.2]]}
        nonpoint_status, nonpoint = post_spatial_artifact(
            base_url, json.dumps(invalid).encode(), crs="EPSG:4326", extra_headers=headers,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert no_rights_status == 422 and "source URI, licence and attribution" in no_rights["error"]["message"]
    assert wrong_crs_status == 422 and "EPSG:4326" in wrong_crs["error"]["message"]
    assert nonpoint_status == 422 and "stable id, Point geometry" in nonpoint["error"]["message"]
