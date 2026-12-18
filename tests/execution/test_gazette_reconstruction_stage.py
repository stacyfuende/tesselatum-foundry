from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tessellatum_foundry.execution.gazette_reconstruction_stage import (
    GazetteReconstructionStageError,
    create_gazette_reconstruction_handler,
)
from tessellatum_foundry.execution.gazette_validation_stage import (
    create_gazette_validation_handler,
)
from tessellatum_foundry.execution.gazette_report_stage import (
    create_gazette_report_handler,
)
from tessellatum_foundry.local import LocalFoundry


_RIGHTS = {
    "license_id": "ODbL-1.0",
    "attribution": "© OpenStreetMap contributors",
    "source_uri": "https://www.openstreetmap.org/copyright",
}


def _ref(record):
    return {
        "artifact_id": record["artifact_id"],
        "version": record["version"],
        "checksum": record["checksum"]["value"],
    }


def _store(foundry, artifact_id, document, *, role, media_type="application/json",
           spatial=None, metadata=None, rights=_RIGHTS):
    return foundry.store_artifact(
        artifact_id=artifact_id, version="1.0.0",
        content=json.dumps(document, ensure_ascii=False, allow_nan=False).encode(),
        created_by="test", media_type=media_type, format_name="json",
        spatial=spatial, rights=rights,
        metadata={"artifact_role": role, **(metadata or {})},
    )


def _fixture(foundry):
    roads = _store(
        foundry, "roads", {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature", "id": "way/101",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.9, -1.2]]},
                "properties": {"osm_id": 101, "osm_type": "way", "name": "Waiyaki Way",
                               "highway": "primary", "oneway": "yes", "route_way_requested": True},
            }, {
                "type": "Feature", "id": "way/202",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.85, -1.25], [36.9, -1.2]]},
                "properties": {"osm_id": 202, "osm_type": "way", "name": "Routing-provider preferred alternative",
                               "highway": "primary", "oneway": "yes", "route_way_requested": True},
            }],
        },
        role="derived_road_network",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                 "geometry_types": ["LineString"]},
        metadata={"acquisition_id": "acq-1"},
    )
    restrictions = _store(
        foundry, "restrictions", {"type": "FeatureCollection", "features": []},
        role="turn_restriction_relations",
        metadata={"acquisition_id": "acq-1"},
    )
    roads_ref, restrictions_ref = _ref(roads), _ref(restrictions)

    road_queue = {
        "workflow": "gazette-route-reconstruction-review",
        "route_id": "GN16879-01", "direction": "outbound", "status": "instructions_selected",
        "instructions": [{
            "instruction_id": "outbound-0000", "sequence": 0,
            "source_text": "Waiyaki Way", "resolution_status": "matched",
            "candidates": [{"source_id": "way/101", "decision": "select", "review": {
                "decision": "select", "reviewer": "reviewer-1",
                "reviewed_at": "2026-12-13T00:00:00Z", "rationale": "Exact road name match",
            }}],
            "status": "selected", "selected_source_id": "way/101",
        }],
        "non_road_instructions": [],
        "route_specification": {
            "source": {"publication": "Kenya Gazette", "notice_number": "16879"},
            "route": {"route_id": "GN16879-01", "origin": "Kikuyu Town",
                      "destination": "Eastleigh Section 3"},
            "direction": {"direction": "outbound", "instructions": [{
                "instruction_type": "road", "source_text": "Waiyaki Way",
                "normalized_text": "waiyaki way", "sequence": 0,
            }]},
        },
    }
    original_road = _store(
        foundry, "road-queue", road_queue, role="gazette_route_review_queue",
        metadata={
            "route_id": "GN16879-01", "direction": "outbound",
            "source_roads_artifact": roads_ref,
            "source_restrictions_artifact": restrictions_ref,
        },
    )
    decision_road = _store(
        foundry, "road-decision", road_queue, role="gazette_route_review_queue",
        metadata={
            "route_id": "GN16879-01", "direction": "outbound",
            "source_roads_artifact": roads_ref,
            "source_restrictions_artifact": restrictions_ref,
            "parent_queue_artifact": _ref(original_road),
            "review_revision": 1,
        },
    )

    gazetteer = _store(
        foundry, "gazetteer", {"type": "FeatureCollection", "features": []},
        role="place_gazetteer",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                 "geometry_types": ["Point"]},
        metadata={},
        rights={"license_id": "CC0-1.0", "attribution": "Test source",
                "source_uri": "https://example.org/places"},
    )
    gazetteer_ref = _ref(gazetteer)
    place_queue = {
        "workflow": "gazette-place-identity-review", "version": "1.0.0",
        "route_id": "GN16879-01",
        "gazetteer_artifact": {
            **gazetteer_ref, "artifact_role": "place_gazetteer",
            "crs": {"authority": "EPSG", "code": 4326},
        },
        "entries": [
            {"entry_id": "terminal-origin", "role": "origin", "sequence": None,
             "status": "selected", "selected_source_id": "place/1",
             "candidates": [{"source_id": "place/1", "name": "Kikuyu Town", "coordinates": [36.8, -1.3],
                             "source_record": {"source": "County gazetteer", "source_version": "2026-01",
                                               "licence": "CC-BY-4.0", "source_uri": "https://example.org/kikuyu",
                                               "attribution": "County Government"},
                             "gazetteer_artifact": {"artifact_id": "gazetteer", "version": "1.0.0",
                                                    "checksum": "sha256:test"},
                             "anchor_approved": True, "max_snap_distance_m": 50,
                             "review": {"reviewer": "reviewer-1", "rationale": "Verified terminal"}}]},
            {"entry_id": "terminal-destination", "role": "destination", "sequence": None,
             "status": "selected", "selected_source_id": "place/2",
             "candidates": [{"source_id": "place/2", "name": "Eastleigh Section 3", "coordinates": [36.9, -1.2],
                             "source_record": {"source": "County gazetteer", "source_version": "2026-01",
                                               "licence": "CC-BY-4.0", "source_uri": "https://example.org/eastleigh",
                                               "attribution": "County Government"},
                             "gazetteer_artifact": {"artifact_id": "gazetteer", "version": "1.0.0",
                                                    "checksum": "sha256:test"},
                             "anchor_approved": True, "max_snap_distance_m": 50,
                             "review": {"reviewer": "reviewer-1", "rationale": "Verified terminal"}}]},
        ],
        "status": "place_anchors_approved",
        "geometry_constraint_status": "approved_terminal_only",
        "route_approval_status": "not_approved",
    }
    original_place = _store(
        foundry, "place-queue", place_queue, role="gazette_place_review_queue",
        metadata={"route_id": "GN16879-01", "source_gazetteer_artifact": gazetteer_ref},
        rights=gazetteer["rights"] if isinstance(gazetteer, dict) else gazetteer.get("rights"),
    )
    decision_place = _store(
        foundry, "place-decision", place_queue, role="gazette_place_review_queue",
        metadata={
            "route_id": "GN16879-01",
            "source_gazetteer_artifact": gazetteer_ref,
            "parent_queue_artifact": _ref(original_place),
            "review_revision": 1,
        },
        rights=original_place.get("rights"),
    )
    return {
        "road_review_queue": _ref(original_road),
        "road_review_decision": _ref(decision_road),
        "place_review_queue": _ref(original_place),
        "place_review_decision": _ref(decision_place),
        "osm_artifacts": {"roads": roads_ref, "restrictions": restrictions_ref},
    }



def _multi_instruction_fixture(foundry, *, disconnect=False):
    checkpoint = _fixture(foundry)
    roads = _store(
        foundry, "multi-roads", {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature", "id": "way/101",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.84, -1.26]]},
                "properties": {"osm_id": 101, "osm_type": "way", "name": "Waiyaki Way",
                               "highway": "primary", "oneway": "yes", "route_way_requested": True},
            }, {
                "type": "Feature", "id": "way/connector",
                "geometry": {"type": "LineString", "coordinates": (
                    [[36.84, -1.26], [36.86, -1.24]]
                    if not disconnect else [[36.84, -1.26], [36.845, -1.255]]
                )},
                "properties": {"highway": "residential", "oneway": "yes"},
            }, {
                "type": "Feature", "id": "way/303",
                "geometry": {"type": "LineString", "coordinates": [[36.86, -1.24], [36.9, -1.2]]},
                "properties": {"osm_id": 303, "osm_type": "way", "name": "Ngara Road",
                               "highway": "primary", "oneway": "yes", "route_way_requested": True},
            }, {
                "type": "Feature", "id": "way/202",
                "geometry": {"type": "LineString", "coordinates": [[36.8, -1.3], [36.9, -1.2]]},
                "properties": {"osm_id": 202, "osm_type": "way", "name": "Provider shortcut",
                               "highway": "primary", "oneway": "yes", "route_way_requested": True},
            }],
        },
        role="derived_road_network",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                 "geometry_types": ["LineString"]},
        metadata={"acquisition_id": "acq-multi"},
    )
    restrictions = _store(
        foundry, "multi-restrictions", {"type": "FeatureCollection", "features": []},
        role="turn_restriction_relations", metadata={"acquisition_id": "acq-multi"},
    )
    roads_ref, restrictions_ref = _ref(roads), _ref(restrictions)

    original_queue_record = foundry.get_artifact(
        checkpoint["road_review_queue"]["artifact_id"],
        checkpoint["road_review_queue"]["version"],
    )
    queue = json.loads(foundry.read_artifact(original_queue_record))
    queue["instructions"] = [
        {
            "instruction_id": "outbound-0000", "sequence": 0,
            "source_text": "Waiyaki Way", "resolution_status": "matched",
            "candidates": [{"source_id": "way/101", "decision": "select", "review": {
                "decision": "select", "reviewer": "reviewer-1",
                "reviewed_at": "2026-12-13T00:00:00Z", "rationale": "Gazette road instruction",
            }}],
            "status": "selected", "selected_source_id": "way/101",
        },
        {
            "instruction_id": "outbound-0001", "sequence": 1,
            "source_text": "Ngara Road", "resolution_status": "matched",
            "candidates": [{"source_id": "way/303", "decision": "select", "review": {
                "decision": "select", "reviewer": "reviewer-1",
                "reviewed_at": "2026-12-13T00:00:00Z", "rationale": "Gazette road instruction",
            }}],
            "status": "selected", "selected_source_id": "way/303",
        },
    ]
    queue["route_specification"]["direction"]["instructions"] = [
        {"instruction_type": "road", "source_text": "Waiyaki Way",
         "normalized_text": "waiyaki way", "sequence": 0},
        {"instruction_type": "road", "source_text": "Ngara Road",
         "normalized_text": "ngara road", "sequence": 1},
    ]
    original = _store(
        foundry, "multi-road-queue", queue, role="gazette_route_review_queue",
        metadata={"route_id": "GN16879-01", "direction": "outbound",
                  "source_roads_artifact": roads_ref,
                  "source_restrictions_artifact": restrictions_ref},
    )
    decision = _store(
        foundry, "multi-road-decision", queue, role="gazette_route_review_queue",
        metadata={"route_id": "GN16879-01", "direction": "outbound",
                  "source_roads_artifact": roads_ref,
                  "source_restrictions_artifact": restrictions_ref,
                  "parent_queue_artifact": _ref(original), "review_revision": 1},
    )
    checkpoint.update({
        "road_review_queue": _ref(original),
        "road_review_decision": _ref(decision),
        "osm_artifacts": {"roads": roads_ref, "restrictions": restrictions_ref},
    })
    return checkpoint


def test_reconstruction_preserves_ordered_gazette_roads_and_unnamed_connector(tmp_path):
    foundry = LocalFoundry(tmp_path / "foundry")
    checkpoint = _multi_instruction_fixture(foundry)
    scope = SimpleNamespace(job_id="job-multi-road", worker_id="worker-a")
    request = {"route_id": "GN16879-01", "direction": "outbound"}

    reconstructed = create_gazette_reconstruction_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint=checkpoint,
    )
    candidate_ref = reconstructed["checkpoint_updates"]["candidate_artifact"]
    candidate_record = foundry.get_artifact(candidate_ref["artifact_id"], candidate_ref["version"])
    candidate = json.loads(foundry.read_artifact(candidate_record))

    assert len(candidate["features"]) == 1
    feature = candidate["features"][0]
    assert feature["properties"]["source_feature_ids"] == [
        "way/101", "way/connector", "way/303",
    ]
    assert feature["properties"]["source_feature_ids"].index("way/101") < (
        feature["properties"]["source_feature_ids"].index("way/303")
    )
    expected_coordinates = [
        [36.8, -1.3], [36.84, -1.26], [36.86, -1.24], [36.9, -1.2],
    ]
    assert len(feature["geometry"]["coordinates"]) == len(expected_coordinates)
    for actual, expected in zip(feature["geometry"]["coordinates"], expected_coordinates):
        assert actual == pytest.approx(expected, abs=1e-8)
    assert "way/202" not in feature["properties"]["source_feature_ids"]

    checkpoint.update(reconstructed["checkpoint_updates"])
    validated = create_gazette_validation_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint=checkpoint,
    )
    assert validated["checkpoint_updates"]["validation_passed"] is True
    assert validated["checkpoint_updates"]["route_approval_status"] == "not_approved"


def test_disconnected_selected_gazette_roads_produce_no_candidate_geometry(tmp_path):
    foundry = LocalFoundry(tmp_path / "foundry")
    checkpoint = _multi_instruction_fixture(foundry, disconnect=True)
    scope = SimpleNamespace(job_id="job-disconnected-roads", worker_id="worker-a")
    request = {"route_id": "GN16879-01", "direction": "outbound"}

    result = create_gazette_reconstruction_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint=checkpoint,
    )

    assert result["outcome"] == "continue"
    assert result["checkpoint_updates"]["candidate_status"] == "no_complete_candidate"
    assert result["checkpoint_updates"]["route_approval_status"] == "not_approved"

    candidate_ref = result["checkpoint_updates"]["candidate_artifact"]
    candidate_record = foundry.get_artifact(candidate_ref["artifact_id"], candidate_ref["version"])
    candidate = json.loads(foundry.read_artifact(candidate_record))
    assert candidate["type"] == "FeatureCollection"
    assert candidate["features"] == []

    report_ref = result["checkpoint_updates"]["reconstruction_report_artifact"]
    report_record = foundry.get_artifact(report_ref["artifact_id"], report_ref["version"])
    report = json.loads(foundry.read_artifact(report_record))
    outbound = next(item for item in report["directions"] if item["direction"] == "outbound")
    assert outbound["status"] == "disconnected_road_sequence"
    assert outbound["geometry"] is None
    assert outbound["gaps"] == [{
        "after_instruction_sequence": 0,
        "instruction_sequence": 1,
        "source_text": "Ngara Road",
        "candidate_feature_ids": ["way/303"],
    }]
    assert report["route_approval_status"] == "not_approved"


def test_reconstruction_uses_only_reviewed_source_artifacts_and_keeps_route_unapproved(tmp_path):
    foundry = LocalFoundry(tmp_path / "foundry")
    checkpoint = _fixture(foundry)
    result = create_gazette_reconstruction_handler()(
        foundry=foundry,
        scope=SimpleNamespace(job_id="job-123", worker_id="worker-a"),
        artifacts=foundry.artifacts,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint=checkpoint,
    )
    assert result["outcome"] == "continue"
    assert result["checkpoint_updates"]["route_approval_status"] == "not_approved"
    candidate_ref = result["checkpoint_updates"]["candidate_artifact"]
    candidate_record = foundry.get_artifact(candidate_ref["artifact_id"], candidate_ref["version"])
    candidate = json.loads(foundry.read_artifact(candidate_record))
    assert candidate["type"] == "FeatureCollection"
    assert candidate_record["metadata"]["artifact_role"] == "gazette_route_candidate_geometry"
    assert candidate_record["metadata"]["roads_artifact"] == checkpoint["osm_artifacts"]["roads"]
    report_ref = result["checkpoint_updates"]["reconstruction_report_artifact"]
    report_record = foundry.get_artifact(report_ref["artifact_id"], report_ref["version"])
    report = json.loads(foundry.read_artifact(report_record))
    assert report["route_approval_status"] == "not_approved"
    assert report["candidate_geometry_artifact"] == candidate_ref


def test_reconstruction_follows_selected_gazette_road_not_provider_preferred_path(tmp_path):
    foundry = LocalFoundry(tmp_path / "foundry")
    checkpoint = _fixture(foundry)
    scope = SimpleNamespace(job_id="job-selected-road", worker_id="worker-a")
    request = {"route_id": "GN16879-01", "direction": "outbound"}

    reconstructed = create_gazette_reconstruction_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint=checkpoint,
    )
    candidate_ref = reconstructed["checkpoint_updates"]["candidate_artifact"]
    candidate_record = foundry.get_artifact(candidate_ref["artifact_id"], candidate_ref["version"])
    candidate = json.loads(foundry.read_artifact(candidate_record))

    assert len(candidate["features"]) == 1
    feature = candidate["features"][0]
    assert feature["properties"]["source_feature_ids"] == ["way/101"]
    coordinates = feature["geometry"]["coordinates"]
    assert len(coordinates) == 2
    assert coordinates[0] == pytest.approx([36.8, -1.3], abs=1e-8)
    assert coordinates[1] == pytest.approx([36.9, -1.2], abs=1e-8)
    assert "way/202" not in feature["properties"]["source_feature_ids"]

    checkpoint.update(reconstructed["checkpoint_updates"])
    validated = create_gazette_validation_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint=checkpoint,
    )
    assert validated["checkpoint_updates"]["validation_passed"] is True
    assert validated["checkpoint_updates"]["route_approval_status"] == "not_approved"


def test_validation_does_not_pass_a_partial_direction_candidate(tmp_path):
    foundry = LocalFoundry(tmp_path / "foundry")
    checkpoint = _fixture(foundry)
    scope = SimpleNamespace(job_id="job-partial-validation", worker_id="worker-a")

    reconstructed = create_gazette_reconstruction_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint=checkpoint,
    )
    candidate_ref = reconstructed["checkpoint_updates"]["candidate_artifact"]
    candidate_record = foundry.get_artifact(candidate_ref["artifact_id"], candidate_ref["version"])
    candidate = json.loads(foundry.read_artifact(candidate_record))

    partial_record = _store(
        foundry, "partial-direction-candidate", candidate,
        role="gazette_route_candidate_geometry",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                 "geometry_types": ["LineString"]},
        metadata={
            "route_id": "GN16879-01", "direction": "outbound",
            "roads_artifact": checkpoint["osm_artifacts"]["roads"],
            "restrictions_artifact": checkpoint["osm_artifacts"]["restrictions"],
            "candidate_status": "partial_candidate_needs_review",
            "geometry_is_operationally_verified": False,
        },
    )
    checkpoint["candidate_artifact"] = _ref(partial_record)

    validated = create_gazette_validation_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint=checkpoint,
    )

    assert validated["checkpoint_updates"]["validation_passed"] is False
    assert validated["checkpoint_updates"]["validation_status"] == "failed_or_incomplete"
    assert validated["checkpoint_updates"]["route_approval_status"] == "not_approved"
    report_ref = validated["checkpoint_updates"]["validation_report_artifact"]
    report_record = foundry.get_artifact(report_ref["artifact_id"], report_ref["version"])
    report = json.loads(foundry.read_artifact(report_record))
    assert any("only part" in issue for issue in report["issues"])
    assert any("every requested direction" in item for item in report["review_requirements"])


def test_reconstruction_rejects_decision_not_linked_to_current_queue(tmp_path):
    foundry = LocalFoundry(tmp_path / "foundry")
    checkpoint = _fixture(foundry)
    checkpoint["road_review_queue"]["checksum"] = "0" * 64
    with pytest.raises(GazetteReconstructionStageError, match="exact queued review"):
        create_gazette_reconstruction_handler()(
            foundry=foundry,
            scope=SimpleNamespace(job_id="job-123", worker_id="worker-a"),
            artifacts=foundry.artifacts,
            request={"route_id": "GN16879-01", "direction": "outbound"},
            checkpoint=checkpoint,
        )



def test_validation_stage_persists_passed_candidate_report_without_approving_route(tmp_path):
    foundry = LocalFoundry(tmp_path / "foundry")
    checkpoint = _fixture(foundry)
    scope = SimpleNamespace(job_id="job-123", worker_id="worker-a")
    reconstructed = create_gazette_reconstruction_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint=checkpoint,
    )
    checkpoint.update(reconstructed["checkpoint_updates"])
    result = create_gazette_validation_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint=checkpoint,
    )
    assert result["outcome"] == "continue"
    assert result["checkpoint_updates"]["route_approval_status"] == "not_approved"
    assert result["checkpoint_updates"]["validation_passed"] is True
    report_ref = result["checkpoint_updates"]["validation_report_artifact"]
    report_record = foundry.get_artifact(report_ref["artifact_id"], report_ref["version"])
    report = json.loads(foundry.read_artifact(report_record))
    assert report["status"] == "passed_structural_source_checks"
    assert report["route_approval_status"] == "not_approved"
    assert report["graph_path_validation"]["passed"] is True



def test_report_stage_finishes_with_validation_success_visible_and_route_unapproved(tmp_path):
    foundry = LocalFoundry(tmp_path / "foundry")
    checkpoint = _fixture(foundry)
    scope = SimpleNamespace(job_id="job-123", worker_id="worker-a")
    reconstruction = create_gazette_reconstruction_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint=checkpoint,
    )
    checkpoint.update(reconstruction["checkpoint_updates"])
    validation = create_gazette_validation_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint=checkpoint,
    )
    checkpoint.update(validation["checkpoint_updates"])
    result = create_gazette_report_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint=checkpoint,
    )
    assert result["outcome"] == "succeeded"
    assert result["checkpoint_updates"]["route_approval_status"] == "not_approved"
    final_ref = result["checkpoint_updates"]["workflow_report_artifact"]
    final_record = foundry.get_artifact(final_ref["artifact_id"], final_ref["version"])
    final_report = json.loads(foundry.read_artifact(final_record))
    assert final_report["validation_passed"] is True
    assert final_report["validation_status"] == "passed_structural_source_checks"
    assert final_report["workflow_status"] == "completed_with_review_requirements"
    assert final_report["candidate_completeness"] == "candidate_produced"
    assert final_report["route_approval_status"] == "not_approved"


def test_unresolved_gazette_place_instruction_survives_reconstruction_and_final_report(tmp_path):
    foundry = LocalFoundry(tmp_path / "foundry")
    checkpoint = _multi_instruction_fixture(foundry)
    scope = SimpleNamespace(job_id="job-unresolved-place", worker_id="worker-a")
    request = {"route_id": "GN16879-01", "direction": "outbound"}

    # Add a Gazette landmark instruction with no approved place identity.
    original_record = foundry.get_artifact(
        checkpoint["road_review_queue"]["artifact_id"],
        checkpoint["road_review_queue"]["version"],
    )
    queue = json.loads(foundry.read_artifact(original_record))
    queue["route_specification"]["direction"]["instructions"].append({
        "instruction_type": "landmark", "source_text": "Waithaka",
        "normalized_text": "waithaka", "sequence": 2,
    })
    queue["non_road_instructions"] = [{
        "instruction_id": "outbound-0002", "sequence": 2,
        "source_text": "Waithaka", "instruction_type": "landmark",
        "status": "unresolved",
        "note": "Requires landmark, junction or terminal resolution; not consumed as a road edge.",
    }]
    original = _store(
        foundry, "unresolved-place-road-queue", queue,
        role="gazette_route_review_queue",
        metadata={
            "route_id": request["route_id"], "direction": request["direction"],
            "source_roads_artifact": checkpoint["osm_artifacts"]["roads"],
            "source_restrictions_artifact": checkpoint["osm_artifacts"]["restrictions"],
        },
    )
    decision = _store(
        foundry, "unresolved-place-road-decision", queue,
        role="gazette_route_review_queue",
        metadata={
            "route_id": request["route_id"], "direction": request["direction"],
            "source_roads_artifact": checkpoint["osm_artifacts"]["roads"],
            "source_restrictions_artifact": checkpoint["osm_artifacts"]["restrictions"],
            "parent_queue_artifact": _ref(original), "review_revision": 1,
        },
    )
    checkpoint["road_review_queue"] = _ref(original)
    checkpoint["road_review_decision"] = _ref(decision)

    reconstructed = create_gazette_reconstruction_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint=checkpoint,
    )
    checkpoint.update(reconstructed["checkpoint_updates"])
    candidate_ref = checkpoint["candidate_artifact"]
    candidate_record = foundry.get_artifact(candidate_ref["artifact_id"], candidate_ref["version"])
    candidate_document = json.loads(foundry.read_artifact(candidate_record))
    place_lineage = candidate_document["metadata"]["gazette_place_anchor_lineage"]
    assert place_lineage["gazetteer_artifact"]["artifact_id"] == "gazetteer"
    assert place_lineage["approved_terminal_anchors"]["origin"]["name"] == "Kikuyu Town"
    assert place_lineage["approved_terminal_anchors"]["origin"]["source_record"]["source"] == "County gazetteer"
    assert place_lineage["approved_terminal_anchors"]["origin"]["review"]["rationale"] == "Verified terminal"
    ledger = candidate_document["metadata"]["gazette_source_instruction_ledger"]
    assert [item["source_text"] for item in ledger] == [
        instruction["source_text"]
        for instruction in queue["route_specification"]["direction"]["instructions"]
    ]
    assert ledger[2]["instruction_id"] == "outbound-0002"
    assert ledger[2]["status"] == "unresolved"
    assert ledger[2]["resolution"]["source_text"] == "Waithaka"
    assert ledger[0]["status"] == "road_feature_selected"
    assert ledger[0]["resolution"]["source_feature_id"] == "way/101"
    assert ledger[0]["resolution"]["selection_status"] == "analyst_selected"
    assert candidate_document["metadata"]["unresolved_source_instruction_ids"] == [
        "outbound-0002",
    ]
    assert candidate_document["metadata"]["route_approval_status"] == "not_approved"
    reconstruction_ref = checkpoint["reconstruction_report_artifact"]
    reconstruction_record = foundry.get_artifact(
        reconstruction_ref["artifact_id"], reconstruction_ref["version"],
    )
    reconstruction_report = json.loads(foundry.read_artifact(reconstruction_record))
    assert reconstruction_report["completeness_status"] == (
        "road_candidate_only_non_road_instructions_unresolved"
    )
    assert reconstruction_report["review_readiness"]["unresolved_non_road_instruction_ids"] == [
        "outbound-0002",
    ]

    validation = create_gazette_validation_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint=checkpoint,
    )
    checkpoint.update(validation["checkpoint_updates"])
    assert checkpoint["validation_passed"] is True

    final = create_gazette_report_handler()(
        foundry=foundry, scope=scope, artifacts=foundry.artifacts,
        request=request, checkpoint=checkpoint,
    )
    final_ref = final["checkpoint_updates"]["workflow_report_artifact"]
    final_record = foundry.get_artifact(final_ref["artifact_id"], final_ref["version"])
    final_report = json.loads(foundry.read_artifact(final_record))
    assert final_report["validation_passed"] is True
    assert final_report["workflow_status"] == "completed_with_incomplete_candidate"
    assert final_report["candidate_completeness"] == "partial"
    assert final_report["unresolved_source_instruction_ids"] == ["outbound-0002"]
    assert final_report["route_approval_status"] == "not_approved"
