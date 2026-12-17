from __future__ import annotations

import json

import pytest

from tessellatum_foundry.api.worker_identity import WorkerJobScope
from tessellatum_foundry.execution.gazette_runtime_handlers import create_gazette_stage_handlers
from tessellatum_foundry.execution.gazette_stage_handlers import (
    GazetteStageInputError,
    create_gazette_core_stage_handlers,
)
from tessellatum_foundry.local import LocalFoundry
from tessellatum_foundry.planning.gazette_route import parse_gazette_route


@pytest.fixture
def foundry(tmp_path):
    return LocalFoundry(tmp_path / "foundry")


@pytest.fixture
def scope():
    return WorkerJobScope(
        tenant_id="tenant-a",
        project_id="project-a",
        job_id="job-123",
        worker_id="worker-a",
        operation="gazette.route.reconstruct",
        stage="route_candidate",
        idempotency_key="job-123:route_candidate",
    )


def _store_gazetteer(foundry):
    document = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "place/1", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]},
             "properties": {"name": "Kikuyu Town", "source": "test gazetteer", "licence": "CC0", "source_uri": "https://example.org/kikuyu", "attribution": "Test Gazetteer"}},
            {"type": "Feature", "id": "place/2", "geometry": {"type": "Point", "coordinates": [36.9, -1.2]},
             "properties": {"name": "Eastleigh Section 3", "source": "test gazetteer", "licence": "CC0", "source_uri": "https://example.org/eastleigh", "attribution": "Test Gazetteer"}},
        ],
    }
    record = foundry.store_artifact(
        artifact_id="places.test",
        version="1.0.0",
        content=json.dumps(document).encode(),
        created_by="test",
        media_type="application/geo+json",
        format_name="geojson",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                 "geometry_types": ["Point"]},
        rights={"source_uri": "https://example.org/gazetteer", "license_id": "CC0-1.0", "attribution": "test source"},
        metadata={"artifact_role": "place_gazetteer"},
    )
    return {
        "artifact_id": record["artifact_id"],
        "version": record["version"],
        "checksum": record["checksum"]["value"],
    }


def _parsed_route():
    return parse_gazette_route(
        source={
            "publication": "Kenya Gazette Vol. CXXVI No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        route={
            "route_id": "GN16879-01",
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        outbound_text="Waiyaki Way",
    )


def _request():
    return {
        "route_id": "GN16879-01",
        "direction": "outbound",
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": "GN16879-01",
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Waiyaki Way",
        "stops": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": "stop-1", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {}},
                {"type": "Feature", "id": "stop-2", "geometry": {"type": "Point", "coordinates": [36.9, -1.2]}, "properties": {}},
            ],
        },
    }


def test_route_candidate_persists_direction_and_keeps_route_unapproved(foundry, scope):
    result = create_gazette_core_stage_handlers()["route_candidate"](
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=_request(), checkpoint={},
    )
    assert result["outcome"] == "continue"
    assert result["checkpoint_updates"]["route_approval_status"] == "not_approved"
    reference = result["checkpoint_updates"]["parsed_route_artifact"]
    record = foundry.get_artifact(reference["artifact_id"], reference["version"])
    document = json.loads(foundry.read_artifact(record))
    assert document["direction"] == "outbound"
    assert len(document["parsed_route"]["directions"]) == 1


def test_route_candidate_rejects_non_point_stops(foundry, scope):
    request = _request()
    request["stops"]["features"][0]["geometry"]["type"] = "LineString"
    with pytest.raises(GazetteStageInputError, match="WGS84 Point"):
        create_gazette_core_stage_handlers()["route_candidate"](
            foundry=foundry, scope=scope, artifacts=foundry.artifacts,
            request=request, checkpoint={},
        )


def test_place_review_persists_queue_and_pauses_for_human_review(foundry, scope):
    gazetteer = _store_gazetteer(foundry)
    request = _request()
    checkpoint = {"parsed_route": _parsed_route(), "gazetteer_artifact": {
        **gazetteer, "artifact_role": "place_gazetteer",
        "crs": {"authority": "EPSG", "code": 4326},
    }}
    result = create_gazette_core_stage_handlers()["place_review"](
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint=checkpoint,
    )
    assert result["outcome"] == "waiting_for_review"
    reference = result["checkpoint_updates"]["place_review_queue"]
    record = foundry.get_artifact(reference["artifact_id"], reference["version"])
    queue = json.loads(foundry.read_artifact(record))
    assert queue["route_approval_status"] == "not_approved"
    assert {entry["role"] for entry in queue["entries"]} >= {"origin", "destination"}
    assert all(entry["status"] == "pending_review" for entry in queue["entries"])
    assert queue["entries"][0]["candidates"][0]["source_record"]["source_uri"] == "https://example.org/kikuyu"
    assert queue["entries"][0]["candidates"][0]["source_record"]["attribution"] == "Test Gazetteer"


def test_road_review_only_pauses_on_exact_queue_role(foundry, scope):
    queue = foundry.store_artifact(
        artifact_id="road.queue", version="1.0.0", content=b'{"workflow":"gazette-route-reconstruction-review"}',
        created_by="test", media_type="application/json", format_name="json",
        metadata={"artifact_role": "gazette_route_review_queue"},
    )
    ref = {"artifact_id": queue["artifact_id"], "version": queue["version"],
           "checksum": queue["checksum"]["value"]}
    result = create_gazette_core_stage_handlers()["road_review"](
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request={}, checkpoint={"road_review_queue": ref},
    )
    assert result["outcome"] == "waiting_for_review"


def test_road_review_rejects_wrong_artifact_role(foundry, scope):
    record = foundry.store_artifact(
        artifact_id="wrong.queue", version="1.0.0", content=b"{}",
        created_by="test", media_type="application/json", format_name="json",
        metadata={"artifact_role": "other"},
    )
    ref = {"artifact_id": record["artifact_id"], "version": record["version"],
           "checksum": record["checksum"]["value"]}
    with pytest.raises(GazetteStageInputError, match="unexpected role"):
        create_gazette_core_stage_handlers()["road_review"](
            foundry=foundry, scope=scope, artifacts=foundry.artifacts,
            request={}, checkpoint={"road_review_queue": ref},
        )


def test_route_candidate_parses_original_notice_text_inside_durable_job(foundry, scope):
    request = {
        "route_id": "GN16879-01",
        "direction": "outbound",
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI—No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
            "page": "6279",
        },
        "route": {
            "route_id": "GN16879-01",
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Kikuyu Road, Waithaka, Waiyaki Way",
        "stops": _request()["stops"],
    }
    result = create_gazette_core_stage_handlers()["route_candidate"](
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint={},
    )
    assert result["outcome"] == "continue"
    assert "gazetteer_artifact" not in result["checkpoint_updates"]
    parsed = result["checkpoint_updates"]["parsed_route"]
    assert parsed["source"]["notice_number"] == "16879"
    assert [item["source_text"] for item in parsed["directions"][0]["instructions"]] == [
        "Kikuyu Road", "Waithaka", "Waiyaki Way",
    ]


def test_place_review_preserves_empty_gazetteer_as_unresolved_entries(foundry, scope):
    empty = foundry.store_artifact(
        artifact_id="places.empty",
        version="1.0.0",
        content=b'{"type":"FeatureCollection","features":[]}',
        created_by="worker-a",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        format_name="geojson",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                 "geometry_types": ["Point"]},
        rights={
            "source_uri": "https://www.openstreetmap.org/copyright",
            "license_id": "ODbL-1.0",
            "attribution": "© OpenStreetMap contributors",
        },
        metadata={"artifact_role": "place_gazetteer"},
    )
    reference = {
        "artifact_id": empty["artifact_id"],
        "version": empty["version"],
        "checksum": empty["checksum"]["value"],
        "artifact_role": "place_gazetteer",
        "crs": {"authority": "EPSG", "code": 4326},
    }
    result = create_gazette_core_stage_handlers()["place_review"](
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=_request(), checkpoint={"parsed_route": _parsed_route(), "gazetteer_artifact": reference},
    )
    assert result["outcome"] == "waiting_for_review"
    queue_ref = result["checkpoint_updates"]["place_review_queue"]
    queue_record = foundry.get_artifact(queue_ref["artifact_id"], queue_ref["version"])
    queue = json.loads(foundry.read_artifact(queue_record))
    assert queue["route_approval_status"] == "not_approved"
    assert {entry["status"] for entry in queue["entries"]} == {"unresolved"}
    assert all(entry["candidates"] == [] for entry in queue["entries"])


def test_route_candidate_rejects_client_supplied_parsed_route(foundry, scope):
    request = _request()
    request["parsed_route"] = _parsed_route()
    with pytest.raises(GazetteStageInputError, match="server-generated"):
        create_gazette_core_stage_handlers()["route_candidate"](
            foundry=foundry, scope=scope, artifacts=foundry.artifacts,
            request=request, checkpoint={},
        )


def test_runtime_composes_all_eight_ordered_gazette_stages():
    handlers = create_gazette_stage_handlers(overpass_transport=lambda *_: b'{"elements":[]}')
    assert set(handlers) == {
        "route_candidate",
        "place_gazetteer_acquisition",
        "source_acquisition",
        "road_review",
        "place_review",
        "reconstruction",
        "validation",
        "report",
    }


def test_route_candidate_accepts_source_and_instructions_without_stop_coordinates(foundry, scope):
    request = _request()
    request.pop("stops")
    result = create_gazette_core_stage_handlers()["route_candidate"](
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint={},
    )
    assert result["outcome"] == "continue"
    assert "stops_artifact" not in result["checkpoint_updates"]
    assert result["detail"]["stop_source"] == "pending_place_discovery"
    assert result["checkpoint_updates"]["route_approval_status"] == "not_approved"
