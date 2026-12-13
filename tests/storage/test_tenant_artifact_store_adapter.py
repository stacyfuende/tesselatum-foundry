from __future__ import annotations

import hashlib
import pytest

from tessellatum_foundry.storage.artifact_catalog import TenantScopedArtifactStore
from tessellatum_foundry.storage.artifacts import ArtifactIntegrityError


class FakeCatalog:
    def __init__(self):
        self.rows = {}
        self.bytes = {}

    @staticmethod
    def _scope(tenant_id, project_id):
        if not tenant_id or not project_id:
            raise ValueError("scope required")
        return tenant_id, project_id

    def put(self, *, tenant_id, project_id, artifact_id, version, content,
            created_by, media_type, format_name=None, spatial=None, rights=None,
            metadata=None):
        checksum = hashlib.sha256(content).hexdigest()
        key = "sha256/" + checksum
        artifact = {
            "artifact_id": artifact_id, "version": version,
            "created_at": "2026-12-13T00:00:00Z", "created_by": created_by,
            "media_type": media_type, "format": format_name,
            "size_bytes": len(content),
            "checksum": {"algorithm": "sha256", "value": checksum},
            "storage": {"uri": "foundry-object://test/" + key,
                        "provider": "test", "object_key": key},
        }
        if spatial is not None:
            artifact["spatial"] = spatial
        if rights is not None:
            artifact["rights"] = rights
        if metadata:
            artifact["metadata"] = metadata
        scope = {"tenant_id": tenant_id, "project_id": project_id}
        self.rows[(tenant_id, project_id, artifact_id, version)] = artifact
        self.bytes[(tenant_id, project_id, artifact_id, version)] = content
        return {"scope": scope, "artifact": artifact}

    def get(self, *, tenant_id, project_id, artifact_id, version):
        key = (tenant_id, project_id, artifact_id, version)
        if key not in self.rows:
            raise FileNotFoundError
        return {"scope": {"tenant_id": tenant_id, "project_id": project_id},
                "artifact": self.rows[key]}

    def read_bytes(self, *, tenant_id, project_id, artifact_id, version):
        self.get(tenant_id=tenant_id, project_id=project_id,
                 artifact_id=artifact_id, version=version)
        return self.bytes[(tenant_id, project_id, artifact_id, version)]


def test_tenant_scoped_adapter_implements_artifact_store_contract():
    catalog = FakeCatalog()
    store = TenantScopedArtifactStore(catalog, tenant_id="tenant-a", project_id="project-a")
    artifact = store.put_bytes(
        artifact_id="roads", version="1.0.0", content=b"geojson",
        created_by="worker", media_type="application/geo+json",
        format_name="GeoJSON",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                 "geometry_types": ["LineString"]},
    )
    assert store.get_artifact("roads", "1.0.0") == artifact
    assert store.read_bytes(artifact) == b"geojson"


def test_tenant_scoped_adapter_cannot_read_another_project():
    catalog = FakeCatalog()
    first = TenantScopedArtifactStore(catalog, tenant_id="tenant-a", project_id="project-a")
    second = TenantScopedArtifactStore(catalog, tenant_id="tenant-a", project_id="project-b")
    artifact = first.put_bytes(
        artifact_id="roads", version="1.0.0", content=b"one",
        created_by="worker", media_type="application/json", format_name="JSON",
    )
    with pytest.raises(FileNotFoundError):
        second.get_artifact("roads", "1.0.0")
    with pytest.raises(FileNotFoundError):
        second.read_bytes(artifact)


def test_tenant_scoped_adapter_rejects_forged_artifact_reference():
    catalog = FakeCatalog()
    store = TenantScopedArtifactStore(catalog, tenant_id="tenant-a", project_id="project-a")
    artifact = store.put_bytes(
        artifact_id="roads", version="1.0.0", content=b"one",
        created_by="worker", media_type="application/json", format_name="JSON",
    )
    forged = {**artifact, "checksum": {"algorithm": "sha256", "value": "0" * 64}}
    with pytest.raises(ArtifactIntegrityError, match="differs"):
        store.read_bytes(forged)
