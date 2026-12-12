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
    claim = _base("claim", "claim-001", {
        "proposition": "A road is part of the gazetted route.",
        "supporting_observation_refs": [{"record_id": "obs-1", "version": "1.0.0"}],
        "contradicting_observation_refs": [],
    })
    saved = store.put_record(claim)
    assert saved["payload"]["supporting_observation_refs"][0]["record_id"] == "obs-1"


def test_assessment_uses_review_state_not_universal_numeric_truth_score(tmp_path: Path):
    store = EvidenceRecordStore(tmp_path)
    assessment = _base("assessment", "assessment-001", {
        "outcome": "requires analyst review",
        "rationale": "Only one source supports the proposition.",
        "review_status": "unreviewed",
        "confidence_qualifier": "low",
    })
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


def test_observation_requires_source_and_acquisition_lineage(tmp_path: Path):
    store = EvidenceRecordStore(tmp_path)
    observation = _base("observation", "obs-missing-lineage", {
        "locator": "page 2, paragraph 4",
        "observed_value": "Eastleigh",
        "extraction_method": "human transcription",
    }, observed_at="2026-12-12T10:00:00Z")
    with pytest.raises(ValueError):
        store.put_record(observation)
