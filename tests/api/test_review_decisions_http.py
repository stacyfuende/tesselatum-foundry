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
        self.content = json.dumps(queue, separators=(",", ":")).encode()
        self.role = role
        self.writes = []
        self.scope = ("tenant-a", "project-a")

    def get(self, *, tenant_id, project_id, artifact_id, version):
        if (tenant_id, project_id) != self.scope or (artifact_id, version) != ("queue-1", "1.0.0"):
            raise FileNotFoundError()
        return {"scope": {"tenant_id": tenant_id, "project_id": project_id}, "artifact": {
            "artifact_id": artifact_id, "version": version, "media_type": "application/json",
            "checksum": {"algorithm": "sha256", "value": hashlib.sha256(self.content).hexdigest()},
            "metadata": {"artifact_role": self.role},
        }}

    def read_bytes(self, **kwargs):
        self.get(**kwargs)
        return self.content

    def put(self, **kwargs):
        self.writes.append(kwargs)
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
