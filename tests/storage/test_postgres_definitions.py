from __future__ import annotations

import json
import os
import uuid

from psycopg import sql
from psycopg.conninfo import make_conninfo
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from tessellatum_foundry.storage.definitions import (
    ImmutableDefinitionError,
)
from tessellatum_foundry.storage.postgres_definitions import PostgresDefinitionStore

_DSN = os.environ.get("FOUNDRY_POSTGIS_DSN")
pytestmark = pytest.mark.skipif(_DSN is None, reason="FOUNDRY_POSTGIS_DSN is not configured")
_ROOT = Path(__file__).resolve().parents[2]
_FIXTURES = _ROOT / "tests" / "fixtures" / "valid"


@pytest.fixture
def definition_stores():
    schema = "definitions_test_" + uuid.uuid4().hex
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')

    def connect():
        return psycopg.connect(
            _DSN,
            row_factory=dict_row,
            options=f"-c search_path={schema}",
        )

    migration = _ROOT / "migrations" / "0006_tenant_scoped_definitions.sql"
    with connect() as conn:
        conn.execute(migration.read_text(encoding="utf-8"))

    try:
        yield (
            PostgresDefinitionStore(connect, tenant_id="tenant-a", project_id="project-a"),
            PostgresDefinitionStore(connect, tenant_id="tenant-a", project_id="project-b"),
            connect,
        )
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')


def _fixture(name: str) -> dict:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


def test_postgres_definition_store_persists_and_verifies_immutable_cell_and_recipe(
    definition_stores,
):
    store, _, _ = definition_stores
    cell = _fixture("cell.valid.json")
    recipe = _fixture("recipe.valid.json")

    cell_record = store.put_cell(cell, created_by="definition-test")
    recipe_record = store.put_recipe(recipe, created_by="definition-test")

    assert store.get_cell(cell["cell_id"], cell["version"]) == cell
    assert store.get_recipe(recipe["recipe_id"], recipe["version"]) == recipe
    assert store.get("cell", cell["cell_id"], cell["version"]) == cell_record
    assert store.get("recipe", recipe["recipe_id"], recipe["version"]) == recipe_record
    assert store.list_records("cell") == [cell_record]
    assert store.list_records("recipe") == [recipe_record]


def test_postgres_definition_store_idempotency_and_conflict(definition_stores):
    store, _, _ = definition_stores
    cell = _fixture("cell.valid.json")

    first = store.put_cell(cell, created_by="definition-test")
    replay = store.put_cell(cell, created_by="definition-test")
    assert replay == first

    with pytest.raises(ImmutableDefinitionError, match="different content or creator"):
        store.put_cell(cell, created_by="different-creator")


def test_postgres_definition_store_is_bound_to_tenant_and_project(definition_stores):
    first, second, _ = definition_stores
    cell = _fixture("cell.valid.json")

    first.put_cell(cell, created_by="definition-test")
    second.put_cell(cell, created_by="definition-test")
    assert first.get_cell(cell["cell_id"], cell["version"]) == cell
    assert second.get_cell(cell["cell_id"], cell["version"]) == cell

    isolated = PostgresDefinitionStore(
        first._connect, tenant_id="tenant-b", project_id="project-a"
    )
    with pytest.raises(FileNotFoundError):
        isolated.get_cell(cell["cell_id"], cell["version"])


def test_postgres_definition_records_are_immutable_at_database_level(definition_stores):
    store, _, connect = definition_stores
    cell = _fixture("cell.valid.json")
    record = store.put_cell(cell, created_by="definition-test")
    definition_id = record["definition_ref"]["definition_id"]
    version = record["definition_ref"]["version"]

    statements = [
        (
            """UPDATE foundry_definitions SET created_by='rewritten'
            WHERE tenant_id=%s AND project_id=%s AND kind='cell'
              AND definition_id=%s AND version=%s""",
            ("tenant-a", "project-a", definition_id, version),
        ),
        (
            """DELETE FROM foundry_definitions
            WHERE tenant_id=%s AND project_id=%s AND kind='cell'
              AND definition_id=%s AND version=%s""",
            ("tenant-a", "project-a", definition_id, version),
        ),
        ("TRUNCATE foundry_definitions", None),
    ]
    for statement, parameters in statements:
        with connect() as conn:
            with conn.transaction():
                conn.execute(
                    "SELECT set_config('foundry.tenant_id','tenant-a',true), "
                    "set_config('foundry.project_id','project-a',true)"
                )
                with pytest.raises(psycopg.Error, match="immutable"):
                    conn.execute(statement, parameters)


def test_postgres_definition_catalog_has_forced_tenant_project_rls(definition_stores):
    _, _, connect = definition_stores
    with connect() as conn:
        row = conn.execute(
            """
            SELECT c.relrowsecurity, c.relforcerowsecurity, p.qual, p.with_check
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            JOIN pg_policies AS p
              ON p.schemaname = n.nspname AND p.tablename = c.relname
            WHERE n.nspname = current_schema()
              AND c.relname = 'foundry_definitions'
            """
        ).fetchone()
    assert row is not None
    assert row["relrowsecurity"] is True
    assert row["relforcerowsecurity"] is True
    assert "foundry.tenant_id" in row["qual"]
    assert "foundry.project_id" in row["qual"]
    assert "foundry.tenant_id" in row["with_check"]
    assert "foundry.project_id" in row["with_check"]


def test_definition_catalog_enforces_rls_for_non_bypass_application_role(definition_stores):
    store, _, connect = definition_stores
    with connect() as conn:
        schema = conn.execute("SELECT current_schema()").fetchone()["current_schema"]

    cell = _fixture("cell.valid.json")
    record = store.put_cell(cell, created_by="rls-test")
    other_tenant_store = PostgresDefinitionStore(
        connect, tenant_id="tenant-b", project_id="project-a"
    )
    other_tenant_store.put_cell(cell, created_by="rls-test")

    role = "foundry_definitions_rls_" + uuid.uuid4().hex
    password = uuid.uuid4().hex
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password)
            )
        )
        admin.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                sql.Identifier(schema), sql.Identifier(role)
            )
        )
        admin.execute(
            sql.SQL("GRANT SELECT, INSERT ON {} TO {}").format(
                sql.Identifier(schema, "foundry_definitions"), sql.Identifier(role)
            )
        )

    dsn = make_conninfo(_DSN, user=role, password=password, options=f"-c search_path={schema}")
    try:
        with psycopg.connect(dsn) as restricted:
            assert restricted.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user"
            ).fetchone() == (False, False)
            with restricted.transaction():
                restricted.execute(
                    "SELECT set_config('foundry.tenant_id', 'tenant-a', true), "
                    "set_config('foundry.project_id', 'project-a', true)"
                )
                rows = restricted.execute(
                    "SELECT tenant_id, project_id FROM foundry_definitions ORDER BY tenant_id"
                ).fetchall()
                assert rows == [("tenant-a", "project-a")]

                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with restricted.transaction():
                        restricted.execute(
                            """
                            INSERT INTO foundry_definitions (
                                tenant_id, project_id, kind, definition_id, version,
                                created_at, created_by, checksum_sha256, payload
                            ) VALUES (
                                'tenant-b', 'project-a', %s, %s, %s,
                                %s, %s, %s, %s::jsonb
                            )
                            """,
                            (
                                record["kind"],
                                record["definition_ref"]["definition_id"],
                                record["definition_ref"]["version"],
                                record["created_at"],
                                record["created_by"],
                                record["checksum"]["value"],
                                json.dumps(record),
                            ),
                        )
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(
                sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
            admin.execute(
                sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
            admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
