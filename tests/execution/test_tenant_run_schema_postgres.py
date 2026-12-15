from __future__ import annotations

import os
import uuid

from psycopg import sql
from psycopg.conninfo import make_conninfo
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

_DSN = os.environ.get("FOUNDRY_POSTGIS_DSN")
pytestmark = pytest.mark.skipif(_DSN is None, reason="FOUNDRY_POSTGIS_DSN is not configured")


@pytest.fixture
def run_schema():
    schema = "run_test_" + uuid.uuid4().hex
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
        / "0005_tenant_scoped_runs.sql"
    )
    with connect() as conn:
        conn.execute(migration.read_text(encoding="utf-8"))

    try:
        yield connect
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')


def _scope(conn, tenant="tenant-a", project="project-a"):
    conn.execute(
        "SELECT set_config('foundry.tenant_id', %s, true), "
        "set_config('foundry.project_id', %s, true)",
        (tenant, project),
    )


def _insert_run(conn, *, tenant="tenant-a", project="project-a", run_id="run-1"):
    _scope(conn, tenant, project)
    conn.execute(
        """
        INSERT INTO foundry_runs (
            tenant_id, project_id, run_id, status, created_at,
            creation_sequence, payload
        ) VALUES (
            %s, %s, %s, 'queued', clock_timestamp(), 1,
            jsonb_build_object('run_id', %s::text, 'status', 'queued')
        )
        """,
        (tenant, project, run_id, run_id),
    )


def test_run_schema_has_forced_tenant_project_rls(run_schema):
    with run_schema() as conn:
        for table in ("foundry_runs", "foundry_run_events", "foundry_validation_reports"):
            row = conn.execute(
                """
                SELECT c.relrowsecurity, c.relforcerowsecurity,
                       p.qual, p.with_check
                FROM pg_class AS c
                JOIN pg_namespace AS n ON n.oid = c.relnamespace
                JOIN pg_policies AS p
                  ON p.schemaname = n.nspname AND p.tablename = c.relname
                WHERE n.nspname = current_schema()
                  AND c.relname = %s
                """,
                (table,),
            ).fetchone()
            assert row is not None
            assert row["relrowsecurity"] is True
            assert row["relforcerowsecurity"] is True
            assert "foundry.tenant_id" in row["qual"]
            assert "foundry.project_id" in row["qual"]
            assert "foundry.tenant_id" in row["with_check"]
            assert "foundry.project_id" in row["with_check"]


def test_run_event_history_is_append_only(run_schema):
    with run_schema() as conn:
        with conn.transaction():
            _insert_run(conn)
            conn.execute(
                """
                INSERT INTO foundry_run_events (
                    tenant_id, project_id, run_id, event_sequence, event_type
                ) VALUES ('tenant-a', 'project-a', 'run-1', 1, 'run_queued')
                """
            )

        with conn.transaction():
            _scope(conn)
            with pytest.raises(psycopg.Error, match="append-only"):
                conn.execute(
                    "UPDATE foundry_run_events SET event_type='rewritten' "
                    "WHERE run_id='run-1'"
                )
        with conn.transaction():
            _scope(conn)
            with pytest.raises(psycopg.Error, match="append-only"):
                conn.execute("DELETE FROM foundry_run_events WHERE run_id='run-1'")
        with conn.transaction():
            with pytest.raises(psycopg.Error, match="append-only"):
                conn.execute("TRUNCATE foundry_run_events")


def test_run_identity_is_unique_within_tenant_and_project(run_schema):
    with run_schema() as conn:
        with conn.transaction():
            _insert_run(conn, tenant="tenant-a", project="project-a")
            _insert_run(conn, tenant="tenant-a", project="project-b")
            conn.execute(
                """
                INSERT INTO foundry_run_events (
                    tenant_id, project_id, run_id, event_sequence, event_type
                ) VALUES ('tenant-a', 'project-a', 'run-1', 1, 'run_queued')
                """
            )
        with conn.transaction():
            rows = conn.execute(
                """
                SELECT project_id, run_id FROM foundry_runs
                WHERE tenant_id=%s AND project_id=%s
                """,
                ("tenant-a", "project-b"),
            ).fetchall()
            assert rows == [{"project_id": "project-b", "run_id": "run-1"}]
            count = conn.execute(
                """
                SELECT count(*) AS n FROM foundry_run_events
                WHERE tenant_id=%s AND project_id=%s
                """,
                ("tenant-a", "project-b"),
            ).fetchone()["n"]
            assert count == 0


def test_run_payload_projection_must_match_indexed_status(run_schema):
    with run_schema() as conn:
        with conn.transaction():
            with pytest.raises(psycopg.Error, match="check constraint"):
                conn.execute(
                    """
                    INSERT INTO foundry_runs (
                        tenant_id, project_id, run_id, status, created_at,
                        creation_sequence, payload
                    ) VALUES (
                        'tenant-a', 'project-a', 'run-bad', 'running',
                        clock_timestamp(), 1,
                        jsonb_build_object('run_id', 'run-bad', 'status', 'queued')
                    )
                    """
                )


def test_validation_report_records_are_immutable(run_schema):
    with run_schema() as conn:
        with conn.transaction():
            _scope(conn)
            conn.execute(
                """
                INSERT INTO foundry_validation_reports (
                    tenant_id, project_id, report_id, checksum_sha256, payload
                ) VALUES (
                    'tenant-a', 'project-a', 'report-1', %s,
                    jsonb_build_object('report_id', 'report-1')
                )
                """,
                ("a" * 64,),
            )

        with conn.transaction():
            _scope(conn)
            with pytest.raises(psycopg.Error, match="immutable"):
                conn.execute(
                    "UPDATE foundry_validation_reports SET report_id='rewritten' "
                    "WHERE report_id='report-1'"
                )
        with conn.transaction():
            _scope(conn)
            with pytest.raises(psycopg.Error, match="immutable"):
                conn.execute(
                    "DELETE FROM foundry_validation_reports WHERE report_id='report-1'"
                )
        with conn.transaction():
            with pytest.raises(psycopg.Error, match="immutable"):
                conn.execute("TRUNCATE foundry_validation_reports")


def test_run_tables_enforce_rls_for_non_bypass_application_role(run_schema):
    connect = run_schema
    with connect() as conn:
        schema = conn.execute("SELECT current_schema()").fetchone()["current_schema"]
        with conn.transaction():
            _insert_run(conn, tenant="tenant-a", project="project-a", run_id="run-a")
            _insert_run(conn, tenant="tenant-b", project="project-a", run_id="run-b")
            conn.execute(
                """
                INSERT INTO foundry_run_events (
                    tenant_id, project_id, run_id, event_sequence, event_type
                ) VALUES
                    ('tenant-a', 'project-a', 'run-a', 1, 'run_queued'),
                    ('tenant-b', 'project-a', 'run-b', 1, 'run_queued')
                """
            )
            conn.execute(
                """
                INSERT INTO foundry_validation_reports (
                    tenant_id, project_id, report_id, checksum_sha256, payload
                ) VALUES
                    ('tenant-a', 'project-a', 'report-a', %s,
                     jsonb_build_object('report_id', 'report-a')),
                    ('tenant-b', 'project-a', 'report-b', %s,
                     jsonb_build_object('report_id', 'report-b'))
                """,
                ("a" * 64, "b" * 64),
            )

    role = "foundry_runs_rls_" + uuid.uuid4().hex
    password = uuid.uuid4().hex
    tables = ("foundry_runs", "foundry_run_events", "foundry_validation_reports")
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
        for table in tables:
            admin.execute(
                sql.SQL("GRANT SELECT, INSERT ON {} TO {}").format(
                    sql.Identifier(schema, table), sql.Identifier(role)
                )
            )

    dsn = make_conninfo(_DSN, user=role, password=password, options=f"-c search_path={schema}")
    try:
        with psycopg.connect(dsn) as restricted:
            assert restricted.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user"
            ).fetchone() == (False, False)
            with restricted.transaction():
                _scope(restricted)
                assert restricted.execute(
                    "SELECT tenant_id FROM foundry_runs ORDER BY tenant_id"
                ).fetchall() == [("tenant-a",)]
                assert restricted.execute(
                    "SELECT tenant_id FROM foundry_run_events ORDER BY tenant_id"
                ).fetchall() == [("tenant-a",)]
                assert restricted.execute(
                    "SELECT tenant_id FROM foundry_validation_reports ORDER BY tenant_id"
                ).fetchall() == [("tenant-a",)]

                rejected = [
                    (
                        """INSERT INTO foundry_runs (
                            tenant_id, project_id, run_id, status, created_at,
                            creation_sequence, payload
                        ) VALUES (
                            'tenant-b', 'project-a', 'injected', 'queued',
                            clock_timestamp(), 99,
                            jsonb_build_object('run_id', 'injected', 'status', 'queued')
                        )"""
                    ),
                    (
                        """INSERT INTO foundry_run_events (
                            tenant_id, project_id, run_id, event_sequence, event_type
                        ) VALUES ('tenant-b', 'project-a', 'run-b', 2, 'injected')"""
                    ),
                    (
                        """INSERT INTO foundry_validation_reports (
                            tenant_id, project_id, report_id, checksum_sha256, payload
                        ) VALUES (
                            'tenant-b', 'project-a', 'injected', %s,
                            jsonb_build_object('report_id', 'injected')
                        )""",
                        ("c" * 64,),
                    ),
                ]
                for statement in rejected:
                    query, *parameters = statement if isinstance(statement, tuple) else (statement,)
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        with restricted.transaction():
                            restricted.execute(query, parameters[0] if parameters else None)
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
