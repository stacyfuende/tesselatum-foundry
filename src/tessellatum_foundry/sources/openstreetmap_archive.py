"""Persist an OSM acquisition as immutable Foundry Artifacts."""

from __future__ import annotations

import json
from typing import Any

from tessellatum_foundry.sources.openstreetmap import OSMExtract
from tessellatum_foundry.storage.artifacts import FileSystemArtifactStore


class OpenStreetMapArtifactArchive:
    """Archive raw OSM bytes and derived road/restriction artifacts."""

    def __init__(self, artifact_store: FileSystemArtifactStore) -> None:
        self.artifact_store = artifact_store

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
            "area_of_interest_wgs84": acquisition["area_of_interest_wgs84"],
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
            artifact_id=f"osm/{acquisition_id}/raw",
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
            artifact_id=f"osm/{acquisition_id}/roads",
            version=version,
            content=roads_bytes,
            created_by=created_by,
            media_type="application/geo+json",
            format_name="geojson",
            spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": "4326"},
                     "geometry_types": ["LineString"]},
            rights=rights,
            metadata={**common_metadata, "artifact_role": "derived_road_network",
                      "raw_artifact_ref": {"artifact_id": raw["artifact_id"], "version": version}},
        )
        restrictions_bytes = self._json_bytes(
            {"type": "FeatureCollection", "features": extract.restriction_relations}
        )
        restrictions = self.artifact_store.put_bytes(
            artifact_id=f"osm/{acquisition_id}/restrictions",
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
            artifact_id=f"osm/{acquisition_id}/manifest",
            version=version,
            content=manifest_bytes,
            created_by=created_by,
            media_type="application/json",
            format_name="foundry-osm-acquisition-manifest",
            rights=rights,
            metadata={**common_metadata, "artifact_role": "acquisition_manifest"},
        )
        return {
            "acquisition_id": acquisition_id,
            "raw": raw,
            "roads": roads,
            "restrictions": restrictions,
            "manifest": manifest_artifact,
        }

    @staticmethod
    def _json_bytes(value: dict[str, Any]) -> bytes:
        return json.dumps(
            value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
