from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from tessellatum_foundry.api.identity import AuthenticatedPrincipal
from tessellatum_foundry.api.reviewer_assertion import ReviewerAssertionSigner
from tessellatum_foundry.api.reconciliation_assertion import ReconciliationAssertionSigner

_DSN = os.environ.get("FOUNDRY_POSTGIS_DSN")
pytestmark = pytest.mark.skipif(not _DSN, reason="FOUNDRY_POSTGIS_DSN is not configured")


@pytest.fixture
def restricted_runtime():
    """Exercise RLS through a real LOGIN connection, never SET ROLE."""
    schema = "runtime_rls_" + uuid.uuid4().hex[:12]
    login_role = "f_rt_" + uuid.uuid4().hex[:12]
    app_role = "f_app_" + uuid.uuid4().hex[:12]
    maintenance_role = "f_maint_" + uuid.uuid4().hex[:12]
    password = uuid.uuid4().hex + uuid.uuid4().hex
    app_password = uuid.uuid4().hex + uuid.uuid4().hex
    maintenance_password = uuid.uuid4().hex + uuid.uuid4().hex
    root = Path(__file__).resolve().parents[2]

    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB "
                    "NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}").format(
                sql.Identifier(login_role), sql.Literal(password)
            )
        )
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB "
                    "NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}").format(
                sql.Identifier(app_role), sql.Literal(app_password)
            )
        )
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB "
                    "NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}").format(
                sql.Identifier(maintenance_role), sql.Literal(maintenance_password)
            )
        )

    def owner_connect():
        return psycopg.connect(
            _DSN,
            options=f"-c search_path={schema},public",
        )

    with owner_connect() as conn:
        for name in (
            "0001_durable_jobs.sql",
            "0002_stage_effect_ledger.sql",
            "0003_stage_effect_reconciliation.sql",
            "0007_durable_job_runtime_rls.sql",
            "0008_job_bound_stage_effects.sql",
            "0009_restrict_security_function_owner.sql",
            "0010_worker_authenticated_job_claim.sql",
            "0011_worker_authenticated_job_heartbeat.sql",
            "0012_worker_authenticated_job_transition.sql",
            "0013_worker_authenticated_stage_effects.sql",
            "0014_worker_authenticated_job_read.sql",
            "0015_application_authenticated_job_create.sql",
            "0016_signed_reviewer_resume.sql",
            "0017_maintenance_expired_lease_quarantine.sql",
            "0018_signed_analyst_reconciliation.sql",
        ):
            conn.execute((root / "migrations" / name).read_text(encoding="utf-8"))

    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO foundry_runtime").format(
                sql.Identifier(schema)
            )
        )
        admin.execute(
            sql.SQL("GRANT foundry_runtime TO {}").format(sql.Identifier(login_role))
        )
        admin.execute(
            sql.SQL("GRANT foundry_runtime TO {}").format(sql.Identifier(app_role))
        )
        admin.execute(
            sql.SQL("GRANT foundry_reviewer_runtime TO {}").format(sql.Identifier(app_role))
        )
        admin.execute(
            sql.SQL("GRANT foundry_maintenance_runtime TO {}").format(sql.Identifier(maintenance_role))
        )
        admin.execute(
            sql.SQL("GRANT foundry_reconciliation_runtime TO {}").format(sql.Identifier(app_role))
        )
        admin.execute(
            """
            INSERT INTO foundry_security.runtime_principals
                (login_role, tenant_id, project_id, worker_id, principal_type, active)
            VALUES (%s, 'tenant-a', 'project-a', 'worker-a', 'worker', true)
            """,
            (login_role,),
        )
        admin.execute(
            """
            INSERT INTO foundry_security.runtime_principals
                (login_role, tenant_id, project_id, worker_id, principal_type, active)
            VALUES (%s, 'tenant-a', 'project-a', NULL, 'application', true)
            """,
            (app_role,),
        )
        admin.execute(
            """
            INSERT INTO foundry_security.runtime_principals
                (login_role, tenant_id, project_id, worker_id, principal_type, active)
            VALUES (%s, 'tenant-a', 'project-a', NULL, 'maintenance', true)
            """,
            (maintenance_role,),
        )
        admin.execute(
            """
            INSERT INTO foundry_security.reviewer_assertion_keys (key_id, secret, active)
            VALUES ('test-review-key', decode(repeat('78',32), 'hex'), true)
            ON CONFLICT (key_id) DO UPDATE
            SET secret = EXCLUDED.secret, active = true
            """
        )
        admin.execute(
            """
            INSERT INTO foundry_security.reconciliation_assertion_keys (key_id, secret, active)
            VALUES ('test-reconciliation-key', decode(repeat('79',32), 'hex'), true)
            ON CONFLICT (key_id) DO UPDATE
            SET secret = EXCLUDED.secret, active = true
            """
        )

    runtime_dsn = make_conninfo(
        _DSN,
        user=login_role,
        password=password,
        options=f"-c search_path={schema},public",
    )
    app_dsn = make_conninfo(
        _DSN,
        user=app_role,
        password=app_password,
        options=f"-c search_path={schema},public",
    )
    maintenance_dsn = make_conninfo(
        _DSN,
        user=maintenance_role,
        password=maintenance_password,
        options=f"-c search_path={schema},public",
    )

    try:
        with owner_connect() as conn:
            for tenant, project, suffix in (
                ("tenant-a", "project-a", "a"),
                ("tenant-b", "project-b", "b"),
                ("tenant-a", "project-a", "c"),
            ):
                job_id = f"job:{suffix}"
                worker_id = f"worker-{suffix}"
                conn.execute(
                    """
                    INSERT INTO foundry_jobs
                        (job_id, tenant_id, project_id, operation, status,
                         idempotency_key, request_checksum, request, worker_id,
                         lease_expires_at, heartbeat_at)
                    VALUES (%s, %s, %s, 'gazette.route.reconstruct', 'running',
                            %s, repeat('a', 64), '{}'::jsonb,
                            %s, clock_timestamp() + interval '1 minute', clock_timestamp())
                    """,
                    (job_id, tenant, project, f"key-{suffix}", worker_id),
                )
                conn.execute(
                    """
                    INSERT INTO foundry_job_events (job_id, event_type)
                    VALUES (%s, 'job_queued')
                    """,
                    (job_id,),
                )
                conn.execute(
                    """
                    INSERT INTO foundry_stage_effects
                        (effect_id, tenant_id, project_id, job_id, worker_id,
                         operation, stage, idempotency_key, request_checksum, request,
                         status, execution_token, lease_expires_at)
                    VALUES (%s, %s, %s, %s, %s, 'gazette.route.reconstruct',
                            'source_acquisition', %s, repeat('b', 64), '{}'::jsonb,
                            'in_progress', %s, clock_timestamp() + interval '1 minute')
                    """,
                    (f"effect:{suffix}", tenant, project, job_id, worker_id,
                     f"effect-key-{suffix}", f"token-{suffix}"),
                )
            conn.execute(
                """
                INSERT INTO foundry_job_events (job_id, event_type, worker_id)
                VALUES ('job:a', 'other_worker_event', 'worker-b')
                """
            )
            conn.execute(
                """
                INSERT INTO foundry_jobs
                    (job_id, tenant_id, project_id, operation, status,
                     idempotency_key, request_checksum, request, worker_id,
                     lease_expires_at, heartbeat_at)
                VALUES ('job:other', 'tenant-a', 'project-a', 'other.operation', 'running',
                        'key-other', repeat('e', 64), '{}'::jsonb, 'worker-a',
                        clock_timestamp() + interval '1 minute', clock_timestamp())
                """
            )
            conn.execute(
                """
                INSERT INTO foundry_job_events (job_id, event_type)
                VALUES ('job:other', 'other_operation_event')
                """
            )
            conn.execute(
                """
                INSERT INTO foundry_jobs
                    (job_id, tenant_id, project_id, operation, status,
                     idempotency_key, request_checksum, request)
                VALUES ('job:queued', 'tenant-a', 'project-a',
                        'gazette.route.reconstruct', 'queued',
                        'key-queued', repeat('c', 64), '{}'::jsonb)
                """
            )
            conn.execute(
                """
                INSERT INTO foundry_jobs
                    (job_id, tenant_id, project_id, operation, status,
                     idempotency_key, request_checksum, request, checkpoint)
                VALUES ('job:review', 'tenant-a', 'project-a',
                        'gazette.route.reconstruct', 'waiting_for_review',
                        'key-review', repeat('d', 64), '{}'::jsonb,
                        jsonb_build_object(
                            'waiting_at_stage', 'road_review',
                            'road_review_queue', jsonb_build_object(
                                'artifact_id', 'queue:review', 'version', '1.0.0',
                                'checksum', repeat('a',64)
                            )
                        ))
                """
            )
            conn.execute(
                """
                INSERT INTO foundry_job_events (job_id, event_type)
                VALUES ('job:queued', 'job_queued'), ('job:review', 'job_waiting_for_review')
                """
            )
        yield runtime_dsn, schema, login_role, app_dsn, maintenance_dsn
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(
                "DELETE FROM foundry_security.runtime_principals WHERE login_role = %s",
                (login_role,),
            )
            admin.execute(
                "DELETE FROM foundry_security.runtime_principals WHERE login_role = %s",
                (app_role,),
            )
            admin.execute(
                "DELETE FROM foundry_security.runtime_principals WHERE login_role = %s",
                (maintenance_role,),
            )
            admin.execute(
                sql.SQL("REVOKE foundry_runtime FROM {}").format(sql.Identifier(login_role))
            )
            admin.execute(
                sql.SQL("REVOKE foundry_runtime FROM {}").format(sql.Identifier(app_role))
            )
            admin.execute(
                sql.SQL("REVOKE foundry_maintenance_runtime FROM {}").format(sql.Identifier(maintenance_role))
            )
            admin.execute(
                sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(login_role))
            )
            admin.execute(
                sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(app_role))
            )
            admin.execute(
                sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(maintenance_role))
            )
            admin.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
            )


def test_application_login_creates_idempotent_jobs_only_with_its_database_scope(restricted_runtime):
    _, _, _, app_dsn, _ = restricted_runtime
    with psycopg.connect(app_dsn) as conn:
        first = conn.execute(
            """
            SELECT foundry_create_application_job(
                'tenant-a', 'project-a', 'spatial.analysis.run',
                'app-idempotency-1', repeat('a',64),
                '{"input":"first"}'::jsonb
            )
            """
        ).fetchone()[0]
        second = conn.execute(
            """
            SELECT foundry_create_application_job(
                'tenant-a', 'project-a', 'spatial.analysis.run',
                'app-idempotency-1', repeat('a',64),
                '{"input":"first"}'::jsonb
            )
            """
        ).fetchone()[0]
        assert first["created"] is True
        assert second["created"] is False
        assert first["job"]["job_id"] == second["job"]["job_id"]
        assert first["job"]["tenant_id"] == "tenant-a"
        assert first["job"]["project_id"] == "project-a"
        assert conn.execute(
            "SELECT count(*) FROM foundry_job_events WHERE job_id=%s",
            (first["job"]["job_id"],),
        ).fetchone()[0] == 1



def test_signed_reviewer_assertion_resumes_job_and_is_database_audited(restricted_runtime):
    _, _, _, app_dsn, _ = restricted_runtime
    secret = b"x" * 32
    signer = ReviewerAssertionSigner(secret, key_id="test-review-key")
    principal = AuthenticatedPrincipal(
        issuer="https://identity.example.test/",
        subject="reviewer-17",
        audience="foundry-api",
        tenant_id="tenant-a",
        project_id="project-a",
        actions=frozenset({"gazette.review.submit"}),
    )
    queue_ref = {
        "artifact_id": "queue:review",
        "version": "1.0.0",
        "checksum": "a" * 64,
    }
    decision_ref = {
        "artifact_id": "decision:review",
        "version": "1.0.0",
        "checksum": "b" * 64,
    }
    assertion = signer.issue(
        principal,
        job_id="job:review",
        queue_artifact=queue_ref,
        decision_artifact=decision_ref,
        now=int(time.time()),
    )
    with psycopg.connect(app_dsn) as conn:
        result = conn.execute(
            "SELECT foundry_resume_gazette_review_job(%s)",
            (assertion,),
        ).fetchone()[0]
        assert result["status"] == "queued"
        assert result["checkpoint"]["road_review_decision"] == decision_ref
        assert result["checkpoint"]["review_resume"]["reviewer_subject"] == (
            "https://identity.example.test/|reviewer-17"
        )
        event = conn.execute(
            """
            SELECT event_type, detail->>'reviewer_issuer', detail->>'reviewer_subject'
            FROM foundry_job_events
            WHERE job_id='job:review' AND event_type='job_review_resumed'
            """
        ).fetchone()
        assert event == (
            "job_review_resumed",
            "https://identity.example.test/",
            "reviewer-17",
        )

    # A second use cannot bind another decision to the same paused review gate.
    with psycopg.connect(app_dsn) as conn:
        with pytest.raises(psycopg.errors.NoDataFound):
            conn.execute(
                "SELECT foundry_resume_gazette_review_job(%s)",
                (assertion,),
            )

    header, payload, signature = assertion.split(".", 2)
    forged_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
    forged = ".".join((header, payload, forged_signature))
    with psycopg.connect(app_dsn) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "SELECT foundry_resume_gazette_review_job(%s)",
                (forged,),
            )

def test_worker_login_cannot_invoke_reviewer_resume(restricted_runtime):
    worker_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(worker_dsn) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "SELECT foundry_resume_gazette_review_job('v1.invalid.invalid.invalid')"
            )


def test_application_login_cannot_forge_scope_or_call_worker_capabilities(restricted_runtime):
    worker_dsn, _, _, app_dsn, _ = restricted_runtime
    with psycopg.connect(app_dsn) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """
                SELECT foundry_create_application_job(
                    'tenant-b', 'project-b', 'spatial.analysis.run',
                    'forged-scope', repeat('b',64), '{}'::jsonb
                )
                """
            )
        conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM foundry_claim_gazette_job(60)")
        conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """
                INSERT INTO foundry_jobs
                    (job_id,tenant_id,project_id,operation,status,idempotency_key,
                     request_checksum,request)
                VALUES ('direct-app','tenant-a','project-a','test','queued',
                        'direct-app',repeat('c',64),'{}'::jsonb)
                """
            )
    with psycopg.connect(worker_dsn) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """
                SELECT foundry_create_application_job(
                    'tenant-a','project-a','spatial.analysis.run',
                    'worker-forged',repeat('d',64),'{}'::jsonb
                )
                """
            )


def test_application_job_idempotency_rejects_changed_request(restricted_runtime):
    _, _, _, app_dsn, _ = restricted_runtime
    with psycopg.connect(app_dsn) as conn:
        conn.execute(
            """
            SELECT foundry_create_application_job(
                'tenant-a','project-a','spatial.analysis.run',
                'app-idempotency-conflict',repeat('e',64),'{"input":"one"}'::jsonb
            )
            """
        )
    with psycopg.connect(app_dsn) as conn:
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(
                """
                SELECT foundry_create_application_job(
                    'tenant-a','project-a','spatial.analysis.run',
                    'app-idempotency-conflict',repeat('f',64),'{"input":"two"}'::jsonb
                )
                """
            )


def test_runtime_rls_uses_authenticated_login_and_ignores_forged_scope(restricted_runtime):
    runtime_dsn, _, login_role, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        identity = conn.execute(
            """
            SELECT session_user::text AS session_user,
                   current_user::text AS current_user,
                   foundry_security.current_tenant_id() AS tenant_id,
                   foundry_security.current_project_id() AS project_id,
                   foundry_security.current_worker_id() AS worker_id
            """
        ).fetchone()
        assert identity == (login_role, login_role, "tenant-a", "project-a", "worker-a")

        assert conn.execute(
            "SELECT job_id FROM foundry_jobs ORDER BY job_id"
        ).fetchall() == [("job:a",), ("job:queued",)]
        assert conn.execute(
            "SELECT job_id FROM foundry_job_events ORDER BY job_id"
        ).fetchall() == [("job:a",), ("job:queued",)]
        assert conn.execute(
            "SELECT effect_id FROM foundry_stage_effects ORDER BY effect_id"
        ).fetchall() == [("effect:a",)]

        with conn.transaction():
            conn.execute(
                "SELECT set_config('foundry.tenant_id', 'tenant-b', true)"
            )
            conn.execute(
                "SELECT set_config('foundry.project_id', 'project-b', true)"
            )
            assert conn.execute(
                "SELECT job_id FROM foundry_jobs ORDER BY job_id"
            ).fetchall() == [("job:a",), ("job:queued",)]
            assert conn.execute(
                "SELECT effect_id FROM foundry_stage_effects ORDER BY effect_id"
            ).fetchall() == [("effect:a",)]


def test_runtime_principal_has_no_direct_mutation_privileges(restricted_runtime):
    runtime_dsn, schema, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        assert conn.execute(
            "SELECT has_table_privilege(current_user, %s, 'INSERT')",
            (f"{schema}.foundry_jobs",),
        ).fetchone() == (False,)
        assert conn.execute(
            "SELECT has_table_privilege(current_user, %s, 'UPDATE')",
            (f"{schema}.foundry_stage_effects",),
        ).fetchone() == (False,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """
                UPDATE foundry_stage_effects
                SET reconciliation_reason = 'forged'
                WHERE effect_id = 'effect:a'
                """
            )


def test_security_definer_identity_helpers_have_restricted_owner(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        owner = conn.execute(
            """
            SELECT role.rolcanlogin, role.rolsuper, role.rolbypassrls,
                   role.rolcreaterole, role.rolcreatedb,
                   pg_get_userbyid(proc.proowner)
            FROM pg_proc AS proc
            JOIN pg_roles AS role ON role.rolname = pg_get_userbyid(proc.proowner)
            WHERE proc.oid = 'foundry_security.current_worker_id()'::regprocedure
            """
        ).fetchone()
        assert owner == (False, False, False, False, False, "foundry_security_owner")
        assert conn.execute(
            "SELECT pg_has_role(session_user, 'foundry_security_owner', 'MEMBER')"
        ).fetchone() == (False,)


def test_runtime_login_is_non_privileged_and_cannot_insert_jobs(restricted_runtime):
    runtime_dsn, _, login_role, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        role_flags = conn.execute(
            """
            SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb
            FROM pg_roles WHERE rolname = session_user
            """
        ).fetchone()
        assert role_flags == (False, False, False, False)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """
                INSERT INTO foundry_jobs
                    (job_id, tenant_id, project_id, operation, status,
                     idempotency_key, request_checksum, request)
                VALUES ('forged', 'tenant-a', 'project-a', 'op', 'queued',
                        'forged', repeat('f', 64), '{}'::jsonb)
                """
            )


def test_worker_claim_is_database_bound_to_the_real_login(restricted_runtime):
    runtime_dsn, _, login_role, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        claimed = conn.execute(
            "SELECT job_id, worker_id, operation, status FROM foundry_claim_gazette_job(45)"
        ).fetchone()
        assert claimed == ("job:queued", "worker-a", "gazette.route.reconstruct", "running")
        assert conn.execute(
            """
            SELECT event_type, worker_id, detail->>'lease_seconds'
            FROM foundry_job_events
            WHERE job_id = 'job:queued' AND event_type = 'job_claimed'
            """
        ).fetchone() == ("job_claimed", "worker-a", "45")
        assert conn.execute(
            "SELECT count(*) FROM foundry_jobs WHERE status='queued'"
        ).fetchone() == (0,)
        assert conn.execute(
            "SELECT pg_has_role(session_user, 'foundry_worker_function_owner', 'MEMBER')"
        ).fetchone() == (False,)
        assert conn.execute(
            """
            SELECT rolcanlogin, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb
            FROM pg_roles WHERE rolname = 'foundry_worker_function_owner'
            """
        ).fetchone() == (False, False, False, False, False)
        assert login_role



def test_worker_job_read_is_bound_to_authenticated_login_and_live_lease(restricted_runtime):
    runtime_dsn, schema, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        own = conn.execute(
            """
            SELECT job_id, worker_id, operation, status
            FROM foundry_get_claimed_gazette_job('job:a')
            """
        ).fetchone()
        assert own == (
            "job:a", "worker-a", "gazette.route.reconstruct", "running"
        )
        assert conn.execute(
            "SELECT * FROM foundry_get_claimed_gazette_job('job:c')"
        ).fetchall() == []
        assert conn.execute(
            "SELECT * FROM foundry_get_claimed_gazette_job('job:other')"
        ).fetchall() == []

    # Expiry is checked in the database, not trusted from the worker process.
    with psycopg.connect(_DSN, options=f"-c search_path={schema},public") as admin:
        admin.execute(
            "UPDATE foundry_jobs SET lease_expires_at=clock_timestamp()-interval '1 second' "
            "WHERE job_id='job:a'"
        )
    with psycopg.connect(runtime_dsn) as conn:
        assert conn.execute(
            "SELECT * FROM foundry_get_claimed_gazette_job('job:a')"
        ).fetchall() == []


def test_worker_job_read_rejects_blank_job_id(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute("SELECT * FROM foundry_get_claimed_gazette_job('  ')")



def test_worker_claim_function_rejects_invalid_lease(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute("SELECT * FROM foundry_claim_gazette_job(4)")


def test_worker_heartbeat_is_bound_to_the_mapped_login_and_live_claim(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        conn.execute("SELECT * FROM foundry_claim_gazette_job(45)")
        heartbeat = conn.execute(
            """
            SELECT job_id, worker_id, status,
                   lease_expires_at > clock_timestamp() AS lease_valid
            FROM foundry_heartbeat_gazette_job('job:queued', 90)
            """
        ).fetchone()
        assert heartbeat == ("job:queued", "worker-a", "running", True)
        assert conn.execute(
            """
            SELECT event_type, worker_id, detail->>'lease_seconds'
            FROM foundry_job_events
            WHERE job_id='job:queued' AND event_type='job_heartbeat'
            """
        ).fetchone() == ("job_heartbeat", "worker-a", "90")


def test_worker_heartbeat_rejects_unowned_or_missing_claim(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            conn.execute("SELECT * FROM foundry_heartbeat_gazette_job('job:review', 60)")


def test_worker_transition_is_bound_to_live_login_claim_and_writes_event(restricted_runtime):
    runtime_dsn, schema, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        updated = conn.execute(
            """
            SELECT job_id, worker_id, status, finished_at IS NOT NULL
            FROM foundry_transition_gazette_job(
                'job:a', 'succeeded', 'job_succeeded', 'report',
                '{"report":"artifact"}'::jsonb, NULL, '[{"artifact_id":"a"}]'::jsonb,
                NULL, '{"source":"worker"}'::jsonb
            )
            """
        ).fetchone()
        assert updated == ("job:a", None, "succeeded", True)
    with psycopg.connect(_DSN, options=f"-c search_path={schema},public") as owner:
        assert owner.execute(
            """
            SELECT event_type, stage, worker_id, detail
            FROM foundry_job_events
            WHERE job_id='job:a' AND event_type='job_succeeded'
            """
        ).fetchone() == ("job_succeeded", "report", "worker-a", {"source": "worker"})


def test_worker_transition_rejects_other_worker_and_non_gazette_job(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    # Each expected database exception aborts its transaction. Use a fresh
    # connection for the second assertion so it tests authorization, not
    # PostgreSQL's failed-transaction guard.
    with psycopg.connect(runtime_dsn) as conn:
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            conn.execute(
                "SELECT * FROM foundry_transition_gazette_job('job:c','failed','job_failed')"
            )
    with psycopg.connect(runtime_dsn) as conn:
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            conn.execute(
                "SELECT * FROM foundry_transition_gazette_job('job:other','failed','job_failed')"
            )


def test_worker_transition_rejects_unsupported_target_status(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute(
                "SELECT * FROM foundry_transition_gazette_job('job:a','reviewed','job_reviewed')"
            )


def test_worker_mutation_functions_have_restricted_owner_and_runtime_only_execute(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        for signature in (
            "foundry_claim_gazette_job(integer)",
            "foundry_heartbeat_gazette_job(text,integer)",
            "foundry_transition_gazette_job(text,text,text,text,jsonb,jsonb,jsonb,jsonb,jsonb)",
            "foundry_begin_gazette_stage_effect(text,text,text,text,text,text,text,jsonb,integer)",
            "foundry_heartbeat_gazette_stage_effect(text,text,text,text,integer)",
            "foundry_complete_gazette_stage_effect(text,text,text,text,jsonb)",
            "foundry_quarantine_gazette_stage_effect(text,text,text,text,text)",
        ):
            row = conn.execute(
                """
                SELECT pg_get_userbyid(proc.proowner),
                       has_function_privilege(session_user, proc.oid, 'EXECUTE'),
                       EXISTS (
                           SELECT 1
                           FROM aclexplode(COALESCE(proc.proacl, acldefault('f', proc.proowner))) AS acl
                           WHERE acl.grantee = 0 AND acl.privilege_type = 'EXECUTE'
                       )
                FROM pg_proc AS proc
                WHERE proc.oid = to_regprocedure(%s)
                """,
                (signature,),
            ).fetchone()
            assert row == ("foundry_worker_function_owner", True, False)
        assert conn.execute(
            """
            SELECT rolcanlogin, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb
            FROM pg_roles WHERE rolname='foundry_worker_function_owner'
            """
        ).fetchone() == (False, False, False, False, False)
        assert conn.execute(
            "SELECT pg_has_role(session_user,'foundry_worker_function_owner','MEMBER')"
        ).fetchone() == (False,)


def test_worker_stage_effect_begin_heartbeat_and_complete_are_login_bound(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        begun = conn.execute(
            """
            SELECT effect_id, job_id, worker_id, operation, stage, status, execution_token
            FROM foundry_begin_gazette_stage_effect(
                'effect:new', 'token:new', 'job:a', 'gazette.route.reconstruct', 'validation',
                'key:new', repeat('c',64), '{"input":"route"}'::jsonb, 90
            )
            """
        ).fetchone()
        assert begun == (
            "effect:new", "job:a", "worker-a", "gazette.route.reconstruct",
            "validation", "in_progress", "token:new",
        )
        heartbeat = conn.execute(
            """
            SELECT effect_id, worker_id,
                   lease_expires_at > clock_timestamp()
            FROM foundry_heartbeat_gazette_stage_effect(
                'effect:new','token:new','job:a','gazette.route.reconstruct',120
            )
            """
        ).fetchone()
        assert heartbeat == ("effect:new", "worker-a", True)
        completed = conn.execute(
            """
            SELECT effect_id, status, result, execution_token, completed_at IS NOT NULL
            FROM foundry_complete_gazette_stage_effect(
                'effect:new','token:new','job:a','gazette.route.reconstruct','{"ok":true}'::jsonb
            )
            """
        ).fetchone()
        assert completed == ("effect:new", "succeeded", {"ok": True}, None, True)


def test_worker_stage_effect_cannot_use_another_workers_job(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            conn.execute(
                """
                SELECT * FROM foundry_begin_gazette_stage_effect(
                    'effect:forged','token:forged','job:c','gazette.route.reconstruct','validation',
                    'key:forged',repeat('d',64),'{}'::jsonb,60
                )
                """
            )


def test_worker_stage_effect_expiry_is_quarantined_not_replayed(restricted_runtime):
    runtime_dsn, schema, _, _, _ = restricted_runtime
    owner_dsn = make_conninfo(_DSN, options=f"-c search_path={schema},public")
    with psycopg.connect(owner_dsn) as owner:
        owner.execute(
            "UPDATE foundry_stage_effects SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE effect_id='effect:a'"
        )
    with psycopg.connect(runtime_dsn) as conn:
        row = conn.execute(
            """
            SELECT effect_id, status, execution_token, reconciliation_reason
            FROM foundry_begin_gazette_stage_effect(
                'effect:replacement','token:replacement','job:a','gazette.route.reconstruct','source_acquisition',
                'effect-key-a',repeat('b',64),'{}'::jsonb,60
            )
            """
        ).fetchone()
        assert row == (
            "effect:a", "reconciliation_required", None, "execution_lease_expired"
        )


def test_worker_login_cannot_directly_mutate_stage_effects(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """
                INSERT INTO foundry_stage_effects
                    (effect_id,tenant_id,project_id,job_id,worker_id,operation,stage,
                     idempotency_key,request_checksum,request,status,execution_token,lease_expires_at)
                VALUES ('direct','tenant-a','project-a','job:a','worker-a',
                        'gazette.route.reconstruct','validation','direct-key',
                        repeat('f',64),'{}'::jsonb,'in_progress','direct-token',
                        clock_timestamp()+interval '1 minute')
                """
            )


def test_worker_gateway_effect_uses_separate_approved_namespace(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        begun = conn.execute(
            """
            SELECT effect_id, operation, job_id, worker_id, status
            FROM foundry_begin_gazette_stage_effect(
                'effect:gateway', 'token:gateway', 'job:a',
                'gazette.route.reconstruct.gateway', 'validation',
                'key:gateway', repeat('e',64), '{"payload":"gateway"}'::jsonb, 60
            )
            """
        ).fetchone()
        assert begun == (
            "effect:gateway", "gazette.route.reconstruct.gateway",
            "job:a", "worker-a", "in_progress",
        )
        completed = conn.execute(
            """
            SELECT status, result
            FROM foundry_complete_gazette_stage_effect(
                'effect:gateway','token:gateway','job:a',
                'gazette.route.reconstruct.gateway','{"cached":true}'::jsonb
            )
            """
        ).fetchone()
        assert completed == ("succeeded", {"cached": True})


def test_worker_cannot_invent_stage_effect_operation_namespace(restricted_runtime):
    runtime_dsn, _, _, _, _ = restricted_runtime
    with psycopg.connect(runtime_dsn) as conn:
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute(
                """
                SELECT * FROM foundry_begin_gazette_stage_effect(
                    'effect:bad-op','token:bad-op','job:a','arbitrary.operation',
                    'validation','key:bad-op',repeat('f',64),'{}'::jsonb,60
                )
                """
            )


def test_maintenance_login_quarantines_expired_jobs_without_replaying_effects(restricted_runtime):
    _, schema, _, _, maintenance_dsn = restricted_runtime
    admin_dsn = make_conninfo(_DSN, options=f"-c search_path={schema},public")
    with psycopg.connect(admin_dsn) as admin:
        admin.execute(
            """
            INSERT INTO foundry_jobs
                (job_id, tenant_id, project_id, operation, status,
                 idempotency_key, request_checksum, request, worker_id,
                 lease_expires_at, heartbeat_at)
            VALUES ('job:expired', 'tenant-a', 'project-a',
                    'gazette.route.reconstruct', 'running',
                    'key-expired', repeat('f',64), '{}'::jsonb, 'worker-a',
                    clock_timestamp() - interval '2 minutes',
                    clock_timestamp() - interval '3 minutes')
            """
        )
        admin.execute(
            """
            INSERT INTO foundry_stage_effects
                (effect_id, tenant_id, project_id, job_id, worker_id,
                 operation, stage, idempotency_key, request_checksum, request,
                 status, execution_token, lease_expires_at)
            VALUES ('effect:expired', 'tenant-a', 'project-a', 'job:expired',
                    'worker-a', 'gazette.route.reconstruct', 'source_acquisition',
                    'effect-expired', repeat('e',64), '{}'::jsonb,
                    'in_progress', 'expired-token',
                    clock_timestamp() + interval '1 minute')
            """
        )
        admin.execute(
            """
            INSERT INTO foundry_jobs
                (job_id, tenant_id, project_id, operation, status,
                 idempotency_key, request_checksum, request, worker_id,
                 lease_expires_at, heartbeat_at)
            VALUES ('job:expired-other-tenant', 'tenant-b', 'project-b',
                    'gazette.route.reconstruct', 'running',
                    'key-expired-other', repeat('9',64), '{}'::jsonb, 'worker-b',
                    clock_timestamp() - interval '2 minutes',
                    clock_timestamp() - interval '3 minutes')
            """
        )

    with psycopg.connect(maintenance_dsn) as maintenance:
        maintenance_login = maintenance.execute("SELECT session_user").fetchone()[0]
        result = maintenance.execute(
            "SELECT foundry_quarantine_expired_gazette_jobs(10)"
        ).fetchone()[0]
        assert result == {
            "recovered_count": 1,
            "quarantined_effect_count": 1,
            "job_ids": ["job:expired"],
        }
        second = maintenance.execute(
            "SELECT foundry_quarantine_expired_gazette_jobs(10)"
        ).fetchone()[0]
        assert second["recovered_count"] == 0
    # Test direct-DML denial in a separate transaction so the expected
    # permission error cannot roll back the successful maintenance operation.
    with psycopg.connect(maintenance_dsn) as maintenance:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            maintenance.execute(
                "UPDATE foundry_jobs SET status='queued' WHERE job_id='job:expired'"
            )

    with psycopg.connect(admin_dsn) as admin:
        job = admin.execute(
            "SELECT status, worker_id, lease_expires_at, error->>'code' "
            "FROM foundry_jobs WHERE job_id='job:expired'"
        ).fetchone()
        assert job == ("failed", None, None, "expired_worker_lease")
        other_tenant_job = admin.execute(
            "SELECT status FROM foundry_jobs WHERE job_id='job:expired-other-tenant'"
        ).fetchone()
        assert other_tenant_job == ("running",)
        unexpired_job = admin.execute(
            "SELECT status FROM foundry_jobs WHERE job_id='job:a'"
        ).fetchone()
        assert unexpired_job == ("running",)
        effect = admin.execute(
            "SELECT status, execution_token, lease_expires_at "
            "FROM foundry_stage_effects WHERE effect_id='effect:expired'"
        ).fetchone()
        assert effect == ("reconciliation_required", None, None)
        event = admin.execute(
            "SELECT event_type, detail->>'policy', detail->>'maintenance_login' "
            "FROM foundry_job_events WHERE job_id='job:expired'"
        ).fetchone()
        assert event == (
            "job_lease_expired_quarantined", "no_automatic_replay", maintenance_login
        )


def test_worker_and_application_cannot_invoke_maintenance_capability(restricted_runtime):
    worker_dsn, _, _, app_dsn, _ = restricted_runtime
    for dsn in (worker_dsn, app_dsn):
        with psycopg.connect(dsn) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT foundry_quarantine_expired_gazette_jobs(10)")


def _reconciliation_assertion(effect_id="effect:a"):
    principal = AuthenticatedPrincipal(
        issuer="https://identity.example.test",
        subject="analyst-17",
        audience="foundry-operator",
        tenant_id="tenant-a",
        project_id="project-a",
        actions=frozenset({"gazette.reconciliation.resolve"}),
    )
    signer = ReconciliationAssertionSigner(bytes.fromhex("79" * 32), key_id="test-reconciliation-key")
    return signer.issue(
        principal,
        effect_id=effect_id,
        evidence={
            "method": "provider_status_lookup",
            "reference": "provider-request-abc",
            "artifact_id": "artifact:proof",
            "version": "1.0.0",
            "checksum": "a" * 64,
        },
        result={
            "provider_status": "completed",
            "output_artifact_id": "artifact:existing",
            "output_checksum": "b" * 64,
        },
    )


def test_analyst_reconciliation_requires_signed_evidence_and_is_single_use(restricted_runtime):
    _, schema, _, app_dsn, _ = restricted_runtime
    owner_dsn = make_conninfo(_DSN, options=f"-c search_path={schema},public")
    with psycopg.connect(owner_dsn) as owner:
        owner.execute(
            """
            UPDATE foundry_stage_effects
            SET status='reconciliation_required', execution_token=NULL,
                lease_expires_at=NULL, reconciliation_reason='provider_response_lost'
            WHERE effect_id='effect:a'
            """
        )
    assertion = _reconciliation_assertion()
    with psycopg.connect(app_dsn) as app:
        resolved = app.execute(
            "SELECT foundry_resolve_stage_effect_reconciliation(%s)", (assertion,)
        ).fetchone()[0]
        assert resolved["effect_id"] == "effect:a"
        assert resolved["status"] == "succeeded"
        assert resolved["resolved_by"] == "https://identity.example.test|analyst-17"
        assert resolved["reconciliation_evidence"]["artifact_id"] == "artifact:proof"
        app.commit()
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            app.execute(
                "SELECT foundry_resolve_stage_effect_reconciliation(%s)", (assertion,)
            )
        app.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute(
                "UPDATE foundry_stage_effects SET status='succeeded' WHERE effect_id='effect:b'"
            )
    with psycopg.connect(owner_dsn) as owner:
        event = owner.execute(
            "SELECT event_type, detail->>'actor_subject', detail->'evidence' "
            "FROM foundry_job_events WHERE job_id='job:a' AND event_type='stage_effect_reconciled'"
        ).fetchone()
        assert event[0] == "stage_effect_reconciled"
        assert event[1] == "analyst-17"
        assert event[2]["artifact_id"] == "artifact:proof"


def test_analyst_reconciliation_rejects_forged_and_cross_tenant_assertions(restricted_runtime):
    _, schema, _, app_dsn, _ = restricted_runtime
    owner_dsn = make_conninfo(_DSN, options=f"-c search_path={schema},public")
    with psycopg.connect(owner_dsn) as owner:
        owner.execute(
            """
            UPDATE foundry_stage_effects
            SET status='reconciliation_required', execution_token=NULL,
                lease_expires_at=NULL, reconciliation_reason='provider_response_lost'
            WHERE effect_id IN ('effect:a','effect:b')
            """
        )
    valid = _reconciliation_assertion()
    forged = valid[:-1] + ("A" if valid[-1] != "A" else "B")
    with psycopg.connect(app_dsn) as app:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute("SELECT foundry_resolve_stage_effect_reconciliation(%s)", (forged,))
        app.rollback()
        cross_scope = _reconciliation_assertion(effect_id="effect:b")
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            app.execute(
                "SELECT foundry_resolve_stage_effect_reconciliation(%s)", (cross_scope,)
            )


def test_worker_and_maintenance_cannot_invoke_analyst_reconciliation(restricted_runtime):
    worker_dsn, _, _, _, maintenance_dsn = restricted_runtime
    for dsn in (worker_dsn, maintenance_dsn):
        with psycopg.connect(dsn) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    "SELECT foundry_resolve_stage_effect_reconciliation(%s)",
                    ("forged.assertion.value.signature",),
                )
