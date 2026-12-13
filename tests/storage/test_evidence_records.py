from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from tessellatum_foundry.storage.evidence import (
    EvidenceRecordStore,
    ImmutableEvidenceRecordError,
)


def _base(record_type: str, record_id: str, payload: dict, **extra):
    return {
        "record_type": record_type,
        "record_id": record_id,
        "version": "1.0.0",
        "created_at": datetime(2026, 12, 12, tzinfo=UTC).isoformat(),
        "created_by": "test-suite",
        "payload": payload,
        **extra,
    }


def _seed_observation(store: EvidenceRecordStore, observation_id: str):
    source_ref = {"record_id": "source-evidence", "version": "1.0.0"}
    acquisition_ref = {"record_id": "acquisition-evidence", "version": "1.0.0"}
    try:
        store.get_record("source", source_ref["record_id"], source_ref["version"])
    except FileNotFoundError:
        store.put_record(_base("source", source_ref["record_id"], {
            "source_type": "official_record",
            "publisher": "Example authority",
            "uri": "https://example.org/records",
            "licence": "public record",
        }))
    try:
        store.get_record("acquisition", acquisition_ref["record_id"], acquisition_ref["version"])
    except FileNotFoundError:
        store.put_record(_base("acquisition", acquisition_ref["record_id"], {
            "retrieved_at": "2026-12-12T10:00:00Z",
            "artifact_refs": [{"artifact_id": "gazette/raw/001", "version": "1.0.0"}],
            "collector": "test-fixture",
            "parameters": {},
        }, source_ref=source_ref))
    return store.put_record(_base("observation", observation_id, {
        "locator": "page 2, paragraph 4",
        "observed_value": observation_id,
        "extraction_method": "human transcription",
    }, source_ref=source_ref, acquisition_ref=acquisition_ref,
       observed_at="2026-12-12T10:00:00Z"))


def test_source_and_acquisition_records_preserve_lineage(tmp_path: Path):
    store = EvidenceRecordStore(tmp_path)
    source = store.put_record(_base("source", "osm-overpass", {
        "source_type": "geospatial_database",
        "publisher": "OpenStreetMap contributors",
        "uri": "https://www.openstreetmap.org/",
        "licence": "ODbL-1.0",
    }))
    acquisition = store.put_record(_base("acquisition", "osm-acq-001", {
        "retrieved_at": "2026-12-12T10:00:00Z",
        "source_timestamp": "2026-12-12T09:59:00Z",
        "artifact_refs": [{"artifact_id": "osm/raw/001", "version": "1.0.0"}],
        "collector": "foundry-overpass",
        "parameters": {"bbox": [36.7, -1.4, 36.9, -1.2]},
    }, source_ref={"record_id": "osm-overpass", "version": "1.0.0"}))
    assert store.get_record("source", "osm-overpass", "1.0.0") == source
    assert store.get_record("acquisition", "osm-acq-001", "1.0.0") == acquisition
    assert acquisition["source_ref"]["record_id"] == "osm-overpass"


def test_claim_requires_explicit_support_and_contradiction_arrays(tmp_path: Path):
    store = EvidenceRecordStore(tmp_path)
    observation = _seed_observation(store, "obs-1")
    claim = _base("claim", "claim-001", {
        "proposition": "A road is part of the gazetted route.",
        "supporting_observation_refs": [{"record_id": "obs-1", "version": "1.0.0"}],
        "contradicting_observation_refs": [],
    })
    saved = store.put_record(claim)
    assert saved["payload"]["supporting_observation_refs"][0]["record_id"] == "obs-1"
    assert observation["record_type"] == "observation"


def test_assessment_uses_review_state_not_universal_numeric_truth_score(tmp_path: Path):
    store = EvidenceRecordStore(tmp_path)
    store.put_record(_base("source", "assessment-source", {
        "source_type": "official_record",
        "publisher": "Example authority",
        "uri": "https://example.org/records",
        "licence": "public record",
    }))
    observation = _seed_observation(store, "assessment-observation")
    claim = store.put_record(_base("claim", "assessment-claim", {
        "proposition": "A route notice includes a road segment.",
        "supporting_observation_refs": [
            {"record_id": observation["record_id"], "version": observation["version"]}
        ],
        "contradicting_observation_refs": [],
    }))
    assessment = _base("assessment", "assessment-001", {
        "outcome": "requires analyst review",
        "rationale": "Only one source supports the proposition.",
        "review_status": "unreviewed",
        "confidence_qualifier": "low",
    }, links=[{"record_id": claim["record_id"], "version": claim["version"]}])
    assert store.put_record(assessment)["payload"]["review_status"] == "unreviewed"


def test_evidence_record_versions_are_immutable(tmp_path: Path):
    store = EvidenceRecordStore(tmp_path)
    source = _base("source", "source-immutable", {
        "source_type": "official_record",
        "publisher": "Example authority",
        "uri": "https://example.org/records",
        "licence": "public record",
    })
    store.put_record(source)
    changed = {**source, "payload": {**source["payload"], "publisher": "Changed"}}
    with pytest.raises(ImmutableEvidenceRecordError):
        store.put_record(changed)


def test_change_event_resolves_before_and_after_evidence(tmp_path: Path):
    store = EvidenceRecordStore(tmp_path)
    before = _seed_observation(store, "observation-before")
    after = _seed_observation(store, "observation-after")
    change = store.put_record(_base("change_event", "change-001", {
        "change_type": "road_name_changed_in_source",
        "before_ref": {"record_id": before["record_id"], "version": before["version"]},
        "after_ref": {"record_id": after["record_id"], "version": after["version"]},
        "comparison_method": "exact source observation comparison",
        "interpretation_status": "observed_source_change",
    }))
    assert change["payload"]["interpretation_status"] == "observed_source_change"


def test_observation_requires_source_and_acquisition_lineage(tmp_path: Path):
    store = EvidenceRecordStore(tmp_path)
    observation = _base("observation", "obs-missing-lineage", {
        "locator": "page 2, paragraph 4",
        "observed_value": "Eastleigh",
        "extraction_method": "human transcription",
    }, observed_at="2026-12-12T10:00:00Z")
    with pytest.raises(ValueError):
        store.put_record(observation)
