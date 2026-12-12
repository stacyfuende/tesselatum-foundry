"""Persist an OSM acquisition as immutable Foundry Artifacts."""

from __future__ import annotations

import json
from typing import Any

from tessellatum_foundry.sources.openstreetmap import OSMExtract
from tessellatum_foundry.storage.artifacts import FileSystemArtifactStore
from tessellatum_foundry.storage.evidence import EvidenceRecordStore


class OpenStreetMapArtifactArchive:
    """Archive raw OSM bytes and derived road/restriction artifacts."""

    def __init__(
        self,
        artifact_store: FileSystemArtifactStore,
        evidence_store: EvidenceRecordStore | None = None,
    ) -> None:
        self.artifact_store = artifact_store
        self.evidence_store = evidence_store or EvidenceRecordStore(
            artifact_store.root / "evidence", artifact_store.contracts
        )

    def persist(self, extract: OSMExtract, *, created_by: str) -> dict[str, Any]:
        """Persist the acquisition without mutating or replacing prior versions."""
        acquisition = extract.acquisition
        acquisition_id = acquisition["acquisition_id"]
        version = "1.0.0"
        common_metadata = {
            "source": "OpenStreetMap",
            "provider": acquisition["provider"],
            "acquisition_id": acquisition_id,
            "retrieved_at": acquisition["retrieved_at"],
            "source_timestamp": acquisition["source_timestamp"],
            "query_sha256": acquisition["query_sha256"],
            "area_of_interest_wgs84": acquisition.get("area_of_interest_wgs84"),
            "requested_osm_way_ids": acquisition.get("requested_osm_way_ids"),
        }
        rights = {
            "license_id": "ODbL-1.0",
            "attribution": acquisition["attribution"],
            "source_uri": acquisition["attribution_url"],
            "restrictions": [
                "Preserve ODbL attribution and assess share-alike obligations for derived databases."
            ],
        }
        raw = self.artifact_store.put_bytes(
            artifact_id=f"osm.{acquisition_id}.raw",
            version=version,
            content=extract.raw_response,
            created_by=created_by,
            media_type="application/json",
            format_name="overpass-json",
            rights=rights,
            metadata={**common_metadata, "artifact_role": "raw_source_response"},
        )
        roads_bytes = self._json_bytes(extract.feature_collection)
        roads = self.artifact_store.put_bytes(
            artifact_id=f"osm.{acquisition_id}.roads",
            version=version,
            content=roads_bytes,
            created_by=created_by,
            media_type="application/vnd.tessellatum.spatial-feature-collection+json",
            format_name="geojson",
            spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                     "geometry_types": ["LineString"]},
            rights=rights,
            metadata={**common_metadata, "artifact_role": "derived_road_network",
                      "raw_artifact_ref": {"artifact_id": raw["artifact_id"], "version": version}},
        )
        restrictions_bytes = self._json_bytes(
            {"type": "FeatureCollection", "features": extract.restriction_relations}
        )
        restrictions = self.artifact_store.put_bytes(
            artifact_id=f"osm.{acquisition_id}.restrictions",
            version=version,
            content=restrictions_bytes,
            created_by=created_by,
            media_type="application/json",
            format_name="overpass-restriction-relations",
            rights=rights,
            metadata={**common_metadata, "artifact_role": "turn_restriction_relations",
                      "raw_artifact_ref": {"artifact_id": raw["artifact_id"], "version": version}},
        )
        manifest = {
            **acquisition,
            "artifact_refs": [
                {"artifact_id": raw["artifact_id"], "version": version},
                {"artifact_id": roads["artifact_id"], "version": version},
                {"artifact_id": restrictions["artifact_id"], "version": version},
            ],
        }
        manifest_bytes = self._json_bytes(manifest)
        manifest_artifact = self.artifact_store.put_bytes(
            artifact_id=f"osm.{acquisition_id}.manifest",
            version=version,
            content=manifest_bytes,
            created_by=created_by,
            media_type="application/json",
            format_name="foundry-osm-acquisition-manifest",
            rights=rights,
            metadata={**common_metadata, "artifact_role": "acquisition_manifest"},
        )
        created_at = acquisition["retrieved_at"]
        try:
            source_record = self.evidence_store.get_record("source", "openstreetmap", version)
        except FileNotFoundError:
            source_record = self.evidence_store.put_record({
                "record_type": "source",
                "record_id": "openstreetmap",
                "version": version,
                "created_at": created_at,
                "created_by": created_by,
                "payload": {
                    "source_type": "geospatial_database",
                    "publisher": "OpenStreetMap contributors",
                    "uri": "https://www.openstreetmap.org/",
                    "licence": "ODbL-1.0",
                    "description": "Collaboratively maintained global geographic database.",
                },
            })
        artifact_records = [raw, roads, restrictions, manifest_artifact]
        acquisition_record = self.evidence_store.put_record({
            "record_type": "acquisition",
            "record_id": acquisition_id,
            "version": version,
            "created_at": created_at,
            "created_by": created_by,
            "source_ref": {
                "record_id": source_record["record_id"],
                "version": source_record["version"],
            },
            "payload": {
                "retrieved_at": acquisition["retrieved_at"],
                "source_timestamp": acquisition["source_timestamp"],
                "artifact_refs": [
                    {"artifact_id": artifact["artifact_id"], "version": artifact["version"]}
                    for artifact in artifact_records
                ],
                "collector": acquisition["collector"],
                "parameters": {
                    "endpoint": acquisition["endpoint"],
                    "query": acquisition["query"],
                    "query_sha256": acquisition["query_sha256"],
                    "area_of_interest_wgs84": acquisition.get("area_of_interest_wgs84"),
                    "requested_osm_way_ids": acquisition.get("requested_osm_way_ids"),
                    "raw_response_sha256": acquisition["raw_response_sha256"],
                },
                "coverage_notes": acquisition["coverage_notes"],
            },
        })
        return {
            "acquisition_id": acquisition_id,
            "raw": raw,
            "roads": roads,
            "restrictions": restrictions,
            "manifest": manifest_artifact,
            "source_record": source_record,
            "acquisition_record": acquisition_record,
        }

    @staticmethod
    def _json_bytes(value: dict[str, Any]) -> bytes:
        return json.dumps(
            value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
