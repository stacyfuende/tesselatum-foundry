from __future__ import annotations

import hashlib
import json

import pytest

from tessellatum_foundry.api.identity import AuthenticatedPrincipal
from tessellatum_foundry.api.review_decisions_http import submit_gazette_review_decision
from tessellatum_foundry.planning.route_review import build_route_review_queue


class Principal:
    issuer = "https://issuer.test/"
    subject = "reviewer-7"
    tenant_id = "tenant-a"
    project_id = "project-a"


class Catalog:
    def __init__(self, queue, role):
        self.scope = ("tenant-a", "project-a")
        self.role = role
        self.writes = []
        self.records = {
            ("queue-1", "1.0.0"): (
                json.dumps(queue, separators=(",", ":")).encode(),
                {"artifact_role": role},
            )
        }

    def get(self, *, tenant_id, project_id, artifact_id, version):
        if (tenant_id, project_id) != self.scope or (artifact_id, version) not in self.records:
            raise FileNotFoundError()
        content, metadata = self.records[(artifact_id, version)]
        return {"scope": {"tenant_id": tenant_id, "project_id": project_id}, "artifact": {
            "artifact_id": artifact_id, "version": version, "media_type": "application/json",
            "checksum": {"algorithm": "sha256", "value": hashlib.sha256(content).hexdigest()},
            "metadata": metadata,
        }}

    def read_bytes(self, *, tenant_id, project_id, artifact_id, version):
        self.get(tenant_id=tenant_id, project_id=project_id, artifact_id=artifact_id, version=version)
        return self.records[(artifact_id, version)][0]

    def put(self, **kwargs):
        self.writes.append(kwargs)
        self.records[(kwargs["artifact_id"], kwargs["version"])] = (
            kwargs["content"], kwargs["metadata"]
        )
        return {"artifact": {
            "artifact_id": kwargs["artifact_id"], "version": kwargs["version"],
            "checksum": {"algorithm": "sha256", "value": hashlib.sha256(kwargs["content"]).hexdigest()},
        }}


def road_queue():
    return build_route_review_queue("GN16879-01", "outbound", [{
        "instruction_id": "outbound-0000",
        "instruction": "Thika Road",
        "status": "matched",
        "candidates": [{"source_id": "way/123", "matched_aliases": []}],
    }, {
        "instruction_id": "outbound-0001",
        "instruction": "Uhuru Highway",
        "status": "matched",
        "candidates": [{"source_id": "way/456", "matched_aliases": []}],
    }])


def principal():
    return AuthenticatedPrincipal(
        issuer="https://issuer.test/", subject="reviewer-7", audience="foundry",
        tenant_id="tenant-a", project_id="project-a",
        actions=frozenset({"gazette.review.submit"}),
    )


def payload(**overrides):
    value = {
        "queue_artifact": {
            "artifact_id": "queue-1", "version": "1.0.0",
            "checksum": hashlib.sha256(json.dumps(road_queue(), separators=(",", ":")).encode()).hexdigest(),
        },
        "decision_artifact_id": "decision-1", "decision_artifact_version": "1.0.0",
        "review_type": "road", "entry_id": "outbound-0000",
        "source_id": "way/123", "decision": "select", "rationale": "Matches the gazetted road name.",
    }
    value.update(overrides)
    return value


def test_road_decision_creates_immutable_child_artifact_with_trusted_reviewer():
    catalog = Catalog(road_queue(), "gazette_route_review_queue")
    result = submit_gazette_review_decision(
        principal=principal(), artifact_catalog=catalog, payload=payload()
    )

    assert result["decision_artifact"]["artifact_id"] == "decision-1"
    assert result["queue_artifact"] == payload()["queue_artifact"]
    write = catalog.writes[0]
    assert write["tenant_id"] == "tenant-a" and write["project_id"] == "project-a"
    assert write["created_by"] == "https://issuer.test/|reviewer-7"
    assert write["metadata"]["parent_queue_artifact"] == payload()["queue_artifact"]
    updated = json.loads(write["content"])
    decision = updated["instructions"][0]["candidates"][0]["review"]
    assert decision["reviewer"] == "https://issuer.test/|reviewer-7"
    assert decision["decision"] == "select"


def test_decision_rejects_wrong_queue_checksum_and_cross_project_reads():
    catalog = Catalog(road_queue(), "gazette_route_review_queue")
    with pytest.raises(ValueError, match="checksum"):
        submit_gazette_review_decision(
            principal=principal(), artifact_catalog=catalog,
            payload=payload(queue_artifact={**payload()["queue_artifact"], "checksum": "0" * 64}),
        )

    catalog.scope = ("tenant-a", "project-b")
    with pytest.raises(FileNotFoundError):
        submit_gazette_review_decision(
            principal=principal(), artifact_catalog=catalog, payload=payload()
        )


def test_decision_rejects_wrong_role_and_unknown_candidate():
    catalog = Catalog(road_queue(), "gazette_place_review_queue")
    with pytest.raises(ValueError, match="role"):
        submit_gazette_review_decision(
            principal=principal(), artifact_catalog=catalog, payload=payload()
        )

    catalog = Catalog(road_queue(), "gazette_route_review_queue")
    with pytest.raises(ValueError, match="not a candidate"):
        submit_gazette_review_decision(
            principal=principal(), artifact_catalog=catalog,
            payload=payload(source_id="way/999"),
        )


def test_decision_rejects_client_supplied_reviewer_or_scope():
    catalog = Catalog(road_queue(), "gazette_route_review_queue")
    with pytest.raises(ValueError, match="unsupported"):
        submit_gazette_review_decision(
            principal=principal(), artifact_catalog=catalog,
            payload=payload(reviewer="forged"),
        )
    with pytest.raises(ValueError, match="unsupported"):
        submit_gazette_review_decision(
            principal=principal(), artifact_catalog=catalog,
            payload=payload(project_id="project-b"),
        )



def test_successive_decisions_accumulate_against_original_paused_queue():
    catalog = Catalog(road_queue(), "gazette_route_review_queue")
    first = submit_gazette_review_decision(
        principal=principal(), artifact_catalog=catalog, payload=payload()
    )
    second_payload = payload(
        decision_artifact_id="decision-2",
        entry_id="outbound-0001",
        source_id="way/456",
        previous_decision_artifact=first["decision_artifact"],
        rationale="Matches the second gazetted road instruction.",
    )
    second = submit_gazette_review_decision(
        principal=principal(), artifact_catalog=catalog, payload=second_payload
    )
    final_queue = json.loads(catalog.records[("decision-2", "1.0.0")][0])
    assert final_queue["instructions"][0]["selected_source_id"] == "way/123"
    assert final_queue["instructions"][1]["selected_source_id"] == "way/456"
    assert second["queue_artifact"] == payload()["queue_artifact"]
    assert second["previous_decision_artifact"] == first["decision_artifact"]
    assert catalog.writes[1]["metadata"]["parent_queue_artifact"] == payload()["queue_artifact"]


def test_previous_decision_must_be_a_child_of_the_same_queue():
    catalog = Catalog(road_queue(), "gazette_route_review_queue")
    catalog.records[("foreign-decision", "1.0.0")] = (
        catalog.records[("queue-1", "1.0.0")][0],
        {"artifact_role": "gazette_route_review_queue", "parent_queue_artifact": {
            "artifact_id": "other-queue", "version": "1.0.0", "checksum": "f" * 64,
        }},
    )
    with pytest.raises(ValueError, match="different queue"):
        submit_gazette_review_decision(
            principal=principal(), artifact_catalog=catalog,
            payload=payload(previous_decision_artifact={
                "artifact_id": "foreign-decision", "version": "1.0.0",
                "checksum": hashlib.sha256(catalog.records[("foreign-decision", "1.0.0")][0]).hexdigest(),
            }),
        )



def place_queue():
    return {
        "workflow": "gazette-place-identity-review",
        "version": "1.0.0",
        "route_id": "GN16879-01",
        "entries": [{
            "entry_id": "terminal-origin",
            "role": "origin",
            "sequence": None,
            "gazette_text": "Kikuyu Town",
            "status": "pending_review",
            "selected_source_id": None,
            "candidates": [{
                "source_id": "place-kikuyu",
                "name": "Kikuyu Town",
                "coordinates": [36.666, -1.245],
                "feature_type": "town",
                "source_record": {"source": "County gazetteer", "source_version": "2026-01", "licence": "CC-BY-4.0"},
                "gazetteer_artifact": {"artifact_id": "places-1", "version": "1.0.0", "checksum": "a" * 64},
                "decision": "pending",
                "review": None,
            }],
        }],
        "status": "review_required",
        "geometry_constraint_status": "requires_explicit_anchor_approval",
        "route_approval_status": "not_approved",
    }


def place_payload(queue, **overrides):
    value = {
        "queue_artifact": {
            "artifact_id": "queue-1", "version": "1.0.0",
            "checksum": hashlib.sha256(json.dumps(queue, separators=(",", ":")).encode()).hexdigest(),
        },
        "decision_artifact_id": "place-decision-1",
        "decision_artifact_version": "1.0.0",
        "review_type": "place",
        "entry_id": "terminal-origin",
        "source_id": "place-kikuyu",
        "decision": "select",
        "rationale": "Matches the Gazette terminal name and source record.",
    }
    value.update(overrides)
    return value


def test_place_identity_and_anchor_approval_accumulate_as_separate_decisions():
    queue = place_queue()
    catalog = Catalog(queue, "gazette_place_review_queue")
    first = submit_gazette_review_decision(
        principal=principal(), artifact_catalog=catalog,
        payload=place_payload(queue),
    )
    with pytest.raises(ValueError, match="Select this place identity"):
        submit_gazette_review_decision(
            principal=principal(), artifact_catalog=catalog,
            payload=place_payload(
                queue, decision_artifact_id="premature-anchor",
                decision="approve_anchor",
                previous_decision_artifact=first["decision_artifact"],
                rationale="Should not pass before identity selection.",
            ),
        )
    second = submit_gazette_review_decision(
        principal=principal(), artifact_catalog=catalog,
        payload=place_payload(
            queue, decision_artifact_id="place-decision-2",
            decision="approve_anchor",
            previous_decision_artifact=first["decision_artifact"],
            rationale="The selected terminal is suitable as a geometry anchor.",
            max_snap_distance_m=35,
        ),
    )
    final_queue = json.loads(catalog.records[("place-decision-2", "1.0.0")][0])
    entry = final_queue["entries"][0]
    assert entry["selected_source_id"] == "place-kikuyu"
    assert entry["candidates"][0]["anchor_approved"] is True
    assert entry["candidates"][0]["max_snap_distance_m"] == 35.0
    assert entry["candidates"][0]["review"]["decision"] == "approve_anchor"
    assert final_queue["route_approval_status"] == "not_approved"
    assert second["queue_artifact"] == first["queue_artifact"]
    assert second["previous_decision_artifact"] == first["decision_artifact"]



def test_decision_retry_returns_existing_immutable_artifact_without_duplicate_write():
    catalog = Catalog(road_queue(), "gazette_route_review_queue")
    request = payload()
    first = submit_gazette_review_decision(
        principal=principal(), artifact_catalog=catalog, payload=request
    )
    assert first["replayed"] is False
    assert len(catalog.writes) == 1

    replay = submit_gazette_review_decision(
        principal=principal(), artifact_catalog=catalog, payload=request
    )
    assert replay["replayed"] is True
    assert replay["decision_artifact"] == first["decision_artifact"]
    assert len(catalog.writes) == 1


def test_decision_artifact_reference_cannot_be_reused_for_a_different_request():
    catalog = Catalog(road_queue(), "gazette_route_review_queue")
    request = payload()
    submit_gazette_review_decision(
        principal=principal(), artifact_catalog=catalog, payload=request
    )
    with pytest.raises(ValueError, match="different request or lineage"):
        submit_gazette_review_decision(
            principal=principal(), artifact_catalog=catalog,
            payload=payload(rationale="A different decision rationale."),
        )
    assert len(catalog.writes) == 1
