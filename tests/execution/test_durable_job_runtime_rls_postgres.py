from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

_DSN = os.environ.get("FOUNDRY_POSTGIS_DSN")
pytestmark = pytest.mark.skipif(not _DSN, reason="FOUNDRY_POSTGIS_DSN is not configured")


@pytest.fixture
def restricted_runtime():
    schema = "runtime_rls_" + uuid.uuid4().hex
    login = "foundry_login_" + uuid.uuid4().hex
    password = uuid.uuid4().hex + uuid.uuid4().hex
    admin_kwargs = conninfo_to_dict(_DSN)

    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    def owner_connect():
        return psycopg.connect(_DSN, options=f"-c search_path={schema},public")

    root = Path(__file__).resolve().parents[2]
    with owner_connect() as conn:
        for name in (
            "0001_durable_jobs.sql",
            "0002_stage_effect_ledger.sql",
            "0003_stage_effect_reconciliation.sql",
            "0007_durable_job_runtime_rls.sql",
        ):
            conn.execute((root / "migrations" / name).read_text(encoding="utf-8"))
        conn.execute(
            """INSERT INTO foundry_jobs
            (job_id,tenant_id,project_id,operation,status,idempotency_key,
             request_checksum,request)
            VALUES
            ('job-a','tenant-a','project-a','op','queued','a',repeat('a',64),'{}'),
            ('job-b','tenant-b','project-b','op','queued','b',repeat('b',64),'{}')"""
        )
        conn.execute(
            """INSERT INTO foundry_job_events(job_id,event_type)
            VALUES ('job-a','visible-a'),('job-b','hidden-b')"""
        )
        conn.execute(
            """INSERT INTO foundry_stage_effects
            (effect_id,tenant_id,project_id,operation,stage,idempotency_key,
             request_checksum,request,status,execution_token,lease_expires_at)
            VALUES
            ('effect-a','tenant-a','project-a','op','stage','a',repeat('a',64),'{}',
             'in_progress','token-a',clock_timestamp()+interval '1 minute'),
            ('effect-b','tenant-b','project-b','op','stage','b',repeat('b',64),'{}',
             'in_progress','token-b',clock_timestamp()+interval '1 minute')"""
        )

    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD %s NOSUPERUSER NOCREATEDB "
                    "NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS").format(
                sql.Identifier(login)
            ),
            (password,),
        )
        admin.execute(
            sql.SQL("GRANT foundry_runtime TO {} WITH INHERIT TRUE, SET TRUE").format(
                sql.Identifier(login)
            )
        )
        admin.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO foundry_runtime").format(
                sql.Identifier(schema)
            )
        )
        admin.execute(
            """INSERT INTO foundry_security.runtime_principals
            (login_role,tenant_id,project_id) VALUES (%s,'tenant-a','project-a')""",
            (login,),
        )

    runtime_kwargs = {
        **admin_kwargs,
        "user": login,
        "password": password,
        "options": f"-c search_path={schema},public",
        "autocommit": True,
    }

    try:
        yield login, lambda: psycopg.connect(**runtime_kwargs)
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(
                "DELETE FROM foundry_security.runtime_principals WHERE login_role=%s",
                (login,),
            )
            admin.execute(
                sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(login))
            )
            admin.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
            )


def test_real_login_is_non_privileged_and_bound_to_one_tenant(restricted_runtime):
    login, connect = restricted_runtime
    with connect() as conn:
        identity = conn.execute(
            """SELECT session_user, current_user,
                      r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb
               FROM pg_roles r WHERE r.rolname=session_user"""
        ).fetchone()
        assert identity == (login, login, False, False, False, False)
        assert conn.execute(
            "SELECT job_id FROM foundry_jobs ORDER BY job_id"
        ).fetchall() == [("job-a",)]
        assert conn.execute(
            "SELECT event_type FROM foundry_job_events ORDER BY event_type"
        ).fetchall() == [("visible-a",)]
        assert conn.execute(
            "SELECT effect_id FROM foundry_stage_effects ORDER BY effect_id"
        ).fetchall() == [("effect-a",)]


def test_caller_gucs_cannot_forge_another_tenant(restricted_runtime):
    _, connect = restricted_runtime
    with connect() as conn:
        conn.execute("SELECT set_config('foundry.tenant_id','tenant-b',false)")
        conn.execute("SELECT set_config('foundry.project_id','project-b',false)")
        assert conn.execute(
            "SELECT job_id FROM foundry_jobs ORDER BY job_id"
        ).fetchall() == [("job-a",)]
        assert conn.execute(
            "SELECT effect_id FROM foundry_stage_effects ORDER BY effect_id"
        ).fetchall() == [("effect-a",)]


def test_runtime_login_cannot_mutate_jobs_or_stage_effects_directly(restricted_runtime):
    _, connect = restricted_runtime
    with connect() as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """INSERT INTO foundry_jobs
                (job_id,tenant_id,project_id,operation,status,idempotency_key,
                 request_checksum,request)
                VALUES ('forged','tenant-a','project-a','op','queued','forged',
                        repeat('f',64),'{}')"""
            )
