from __future__ import annotations

import os
import uuid

from psycopg import sql
from psycopg.conninfo import make_conninfo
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


def test_catalog_rls_is_enforced_for_non_superuser_non_bypass_role(artifact_catalog):
    catalog, _, _ = artifact_catalog
    _put(catalog, tenant="tenant-a", project="project-a", content=b"visible")
    _put(catalog, tenant="tenant-b", project="project-a", content=b"hidden")

    role = "foundry_rls_" + uuid.uuid4().hex
    password = uuid.uuid4().hex
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password)
            )
        )
        admin.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                sql.Identifier(admin.info.parameter_status("search_path").split(",")[0].strip('"')),
                sql.Identifier(role),
            )
        )
        admin.execute(
            sql.SQL("GRANT SELECT, INSERT ON foundry_artifacts TO {}").format(
                sql.Identifier(role)
            )
        )

    # Reuse the fixture's isolated schema in the restricted connection.
    schema = None
    with psycopg.connect(_DSN) as admin:
        schema = admin.execute(
            "SELECT n.nspname FROM pg_namespace n "
            "JOIN pg_class c ON c.relnamespace=n.oid "
            "WHERE c.relname='foundry_artifacts' AND n.nspname LIKE 'artifact_test_%' "
            "ORDER BY n.oid DESC LIMIT 1"
        ).fetchone()[0]
    dsn = make_conninfo(
        _DSN, user=role, password=password, options=f"-c search_path={schema}"
    )
    try:
        with psycopg.connect(dsn) as restricted:
            role_flags = restricted.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user"
            ).fetchone()
            assert role_flags == (False, False)

            with restricted.transaction():
                restricted.execute(
                    "SELECT set_config('foundry.tenant_id', 'tenant-a', true), "
                    "set_config('foundry.project_id', 'project-a', true)"
                )
                rows = restricted.execute(
                    "SELECT tenant_id, project_id FROM foundry_artifacts ORDER BY tenant_id"
                ).fetchall()
                assert rows == [("tenant-a", "project-a")]

                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    restricted.execute(
                        """
                        INSERT INTO foundry_artifacts (
                            tenant_id, project_id, artifact_id, version, created_by,
                            media_type, size_bytes, checksum_sha256, storage_provider,
                            object_key, metadata
                        ) VALUES (
                            'tenant-b', 'project-a', 'injected', '1.0.0', 'worker',
                            'application/geo+json', 1, %s, 'test-memory', 'object',
                            '{}'::jsonb
                        )
                        """,
                        ("c" * 64,),
                    )
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(
                sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.foundry_artifacts FROM {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
            admin.execute(
                sql.SQL("REVOKE ALL PRIVILEGES ON SCHEMA {} FROM {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
            admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
