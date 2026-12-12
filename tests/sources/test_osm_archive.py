from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from tessellatum_foundry.sources.openstreetmap import (
    BoundingBox,
    acquire_current_roads,
)
from tessellatum_foundry.sources.openstreetmap_archive import OpenStreetMapArtifactArchive
from tessellatum_foundry.storage.artifacts import FileSystemArtifactStore


def test_archives_raw_and_derived_osm_artifacts_with_lineage(tmp_path: Path):
    payload = json.dumps({
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [{
            "type": "way", "id": 123, "version": 2,
            "timestamp": "2026-12-12T09:00:00Z",
            "tags": {"highway": "residential", "name": "Test Road"},
            "geometry": [{"lat": -1.3, "lon": 36.8}, {"lat": -1.31, "lon": 36.81}],
        }],
    }).encode()
    extract = acquire_current_roads(
        BoundingBox(36.7, -1.4, 36.9, -1.2),
        transport=lambda *_: payload,
        retrieved_at=datetime(2026, 12, 12, 10, 5, tzinfo=UTC),
    )
    store = FileSystemArtifactStore(tmp_path / "artifacts")
    archive = OpenStreetMapArtifactArchive(store)

    refs = archive.persist(extract, created_by="test-suite")
    raw_bytes = store.read_bytes(refs["raw"])
    road_bytes = store.read_bytes(refs["roads"])
    manifest = json.loads(store.read_bytes(refs["manifest"]))

    assert raw_bytes == payload
    assert json.loads(road_bytes)["features"][0]["properties"]["osm_id"] == 123
    assert refs["raw"]["metadata"]["acquisition_id"] == extract.acquisition["acquisition_id"]
    assert refs["roads"]["metadata"]["raw_artifact_ref"]["artifact_id"] == refs["raw"]["artifact_id"]
    assert refs["manifest"]["metadata"]["artifact_role"] == "acquisition_manifest"
    assert manifest["artifact_refs"][0]["artifact_id"] == refs["raw"]["artifact_id"]
    assert refs["raw"]["rights"]["license_id"] == "ODbL-1.0"
    source_record = archive.evidence_store.get_record("source", "openstreetmap", "1.0.0")
    acquisition_record = archive.evidence_store.get_record(
        "acquisition", extract.acquisition["acquisition_id"], "1.0.0"
    )
    assert acquisition_record["source_ref"] == {
        "record_id": source_record["record_id"],
        "version": source_record["version"],
    }
    assert len(acquisition_record["payload"]["artifact_refs"]) == 4
    assert {
        item["artifact_id"] for item in acquisition_record["payload"]["artifact_refs"]
    } == {
        refs["raw"]["artifact_id"],
        refs["roads"]["artifact_id"],
        refs["restrictions"]["artifact_id"],
        refs["manifest"]["artifact_id"],
    }
