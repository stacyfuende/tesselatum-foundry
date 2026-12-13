from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from tessellatum_foundry.storage.artifact_catalog import (
    ArtifactCatalogConflict,
    PostgresArtifactCatalog,
)
from tessellatum_foundry.storage.artifacts import ArtifactIntegrityError

_DSN = os.environ.get("FOUNDRY_POSTGIS_DSN")
pytestmark = pytest.mark.skipif(_DSN is None, reason="FOUNDRY_POSTGIS_DSN is not configured")


class MemoryObjectStore:
    provider = "test-memory"

    def __init__(self):
        self.objects = {}

    def put(self, content: bytes) -> str:
        import hashlib

        key = hashlib.sha256(content).hexdigest()
        self.objects.setdefault(key, content)
        return key

    def get(self, object_key: str) -> bytes:
        return self.objects[object_key]


@pytest.fixture
def artifact_catalog():
    schema = "artifact_test_" + uuid.uuid4().hex
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')

    def connect():
        return psycopg.connect(
            _DSN,
            row_factory=dict_row,
            options=f"-c search_path={schema}",
        )

    migration = (
        Path(__file__).resolve().parents[2]
        / "migrations"
        / "0004_tenant_artifact_catalog.sql"
    )
    with connect() as conn:
        conn.execute(migration.read_text(encoding="utf-8"))

    store = MemoryObjectStore()
    try:
        yield PostgresArtifactCatalog(connect, store), connect, store
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')


def _put(catalog, *, tenant="tenant-a", project="project-a", content=b"geojson", **overrides):
    values = {
        "tenant_id": tenant,
        "project_id": project,
        "artifact_id": "roads",
        "version": "1.0.0",
        "content": content,
        "created_by": "worker-1",
        "media_type": "application/geo+json",
        "format_name": "GeoJSON",
        "spatial": {"kind": "vector", "crs": {"authority": "EPSG", "code": 4326}},
        "rights": {"license_id": "ODbL-1.0"},
        "metadata": {"artifact_role": "road_network"},
    }
    values.update(overrides)
    return catalog.put(**values)


def test_catalog_is_scoped_by_tenant_and_project(artifact_catalog):
    catalog, _, _ = artifact_catalog
    _put(catalog)

    with pytest.raises(FileNotFoundError):
        catalog.get(
            tenant_id="tenant-b", project_id="project-a",
            artifact_id="roads", version="1.0.0",
        )
    with pytest.raises(FileNotFoundError):
        catalog.get(
            tenant_id="tenant-a", project_id="project-b",
            artifact_id="roads", version="1.0.0",
        )


def test_same_artifact_identity_can_exist_in_separate_projects(artifact_catalog):
    catalog, _, _ = artifact_catalog
    first = _put(catalog, tenant="tenant-a", project="project-a", content=b"one")
    second = _put(catalog, tenant="tenant-a", project="project-b", content=b"two")

    assert first["artifact"]["checksum"]["value"] != second["artifact"]["checksum"]["value"]
    assert first["scope"] != second["scope"]
    assert catalog.read_bytes(
        tenant_id="tenant-a", project_id="project-a",
        artifact_id="roads", version="1.0.0",
    ) == b"one"
    assert catalog.read_bytes(
        tenant_id="tenant-a", project_id="project-b",
        artifact_id="roads", version="1.0.0",
    ) == b"two"


def test_put_is_idempotent_for_exact_immutable_version(artifact_catalog):
    catalog, _, _ = artifact_catalog
    first = _put(catalog)
    second = _put(catalog)
    assert first == second


def test_put_rejects_different_content_or_metadata_for_existing_version(artifact_catalog):
    catalog, _, _ = artifact_catalog
    _put(catalog)
    with pytest.raises(ArtifactCatalogConflict, match="different content or metadata"):
        _put(catalog, content=b"changed")


def test_read_verifies_object_checksum_and_size(artifact_catalog):
    catalog, _, store = artifact_catalog
    record = _put(catalog)
    key = record["artifact"]["storage"]["object_key"]
    store.objects[key] = b"tampered"

    with pytest.raises(ArtifactIntegrityError, match="checksum verification"):
        catalog.read_bytes(
            tenant_id="tenant-a", project_id="project-a",
            artifact_id="roads", version="1.0.0",
        )


def test_catalog_rejects_update_delete_and_truncate(artifact_catalog):
    catalog, connect, _ = artifact_catalog
    _put(catalog)
    with connect() as conn:
        with conn.transaction():
            conn.execute(
                "SELECT set_config('foundry.tenant_id', 'tenant-a', true), "
                "set_config('foundry.project_id', 'project-a', true)"
            )
            with pytest.raises(psycopg.Error, match="immutable"):
                conn.execute(
                    "UPDATE foundry_artifacts SET created_by='rewritten' "
                    "WHERE artifact_id='roads'"
                )
        with conn.transaction():
            conn.execute(
                "SELECT set_config('foundry.tenant_id', 'tenant-a', true), "
                "set_config('foundry.project_id', 'project-a', true)"
            )
            with pytest.raises(psycopg.Error, match="immutable"):
                conn.execute("DELETE FROM foundry_artifacts WHERE artifact_id='roads'")
        with conn.transaction():
            with pytest.raises(psycopg.Error, match="append-only"):
                conn.execute("TRUNCATE foundry_artifacts")


def test_catalog_enables_forced_tenant_project_rls(artifact_catalog):
    _, connect, _ = artifact_catalog
    with connect() as conn:
        row = conn.execute(
            """
            SELECT c.relrowsecurity, c.relforcerowsecurity,
                   p.policyname, p.qual, p.with_check
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            JOIN pg_policies AS p
              ON p.schemaname = n.nspname AND p.tablename = c.relname
            WHERE n.nspname = current_schema()
              AND c.relname = 'foundry_artifacts'
              AND p.policyname = 'foundry_artifacts_tenant_project_isolation'
            """
        ).fetchone()
    assert row is not None
    assert row["relrowsecurity"] is True
    assert row["relforcerowsecurity"] is True
    assert "foundry.tenant_id" in row["qual"]
    assert "foundry.project_id" in row["qual"]
    assert "foundry.tenant_id" in row["with_check"]
    assert "foundry.project_id" in row["with_check"]
