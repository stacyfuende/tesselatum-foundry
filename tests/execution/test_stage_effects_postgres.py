from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from psycopg import sql as psypsql
from psycopg.conninfo import make_conninfo
import pytest
from psycopg.rows import dict_row

from tessellatum_foundry.execution.stage_effects import (
    PostgresStageEffectLedger, StageEffectConflict, StageEffectError,
    StageEffectInProgress, StageEffectReconciliationRequired,
)

_DSN = os.environ.get("FOUNDRY_POSTGIS_DSN")
pytestmark = pytest.mark.skipif(not _DSN, reason="FOUNDRY_POSTGIS_DSN is not configured")


@pytest.fixture
def ledger():
    schema = "effect_test_" + uuid.uuid4().hex[:12]
    login_role = "f_effect_" + uuid.uuid4().hex[:12]
    password = uuid.uuid4().hex + uuid.uuid4().hex
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
        admin.execute(
            f'CREATE ROLE "{login_role}" LOGIN INHERIT NOSUPERUSER NOCREATEDB '
            f'NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %s',
            (password,),
        )

    def owner_connect():
        return psycopg.connect(
            _DSN, row_factory=dict_row, options=f"-c search_path={schema},public"
        )

    with owner_connect() as conn:
        for name in (
            "0001_durable_jobs.sql", "0002_stage_effect_ledger.sql",
            "0003_stage_effect_reconciliation.sql", "0007_durable_job_runtime_rls.sql",
            "0008_job_bound_stage_effects.sql", "0009_restrict_security_function_owner.sql",
            "0010_worker_authenticated_job_claim.sql",
            "0011_worker_authenticated_job_heartbeat.sql",
            "0012_worker_authenticated_job_transition.sql",
            "0013_worker_authenticated_stage_effects.sql",
        ):
            conn.execute((Path(__file__).resolve().parents[2] / "migrations" / name).read_text(encoding="utf-8"))

    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(
            psypsql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                psypsql.Identifier(schema), psycopg.sql.Identifier(login_role)
            )
        )
        admin.execute(
            psycopg.sql.SQL("GRANT foundry_runtime TO {}").format(
                psycopg.sql.Identifier(login_role)
            )
        )
        admin.execute(
            """
            INSERT INTO foundry_security.runtime_principals
                (login_role,tenant_id,project_id,worker_id,principal_type,active)
            VALUES (%s,'tenant-a','project-a','worker-a','worker',true)
            """,
            (login_role,),
        )

    runtime_dsn = make_conninfo(
        _DSN, user=login_role, password=password,
        options=f"-c search_path={schema},public",
    )

    with owner_connect() as conn:
        conn.execute(
            """
            INSERT INTO foundry_jobs
                (job_id,tenant_id,project_id,operation,status,idempotency_key,
                 request_checksum,request,worker_id,lease_expires_at,heartbeat_at)
            VALUES ('job-a','tenant-a','project-a','gazette.route.reconstruct',
                    'running','job-key',repeat('a',64),'{}'::jsonb,'worker-a',
                    clock_timestamp()+interval '10 minutes',clock_timestamp())
            """
        )

    def worker_connect():
        return psycopg.connect(runtime_dsn, row_factory=dict_row)

    try:
        yield PostgresStageEffectLedger(worker_connect), owner_connect
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(
                "DELETE FROM foundry_security.runtime_principals WHERE login_role=%s",
                (login_role,),
            )
            admin.execute(
                psycopg.sql.SQL("REVOKE foundry_runtime FROM {}").format(
                    psycopg.sql.Identifier(login_role)
                )
            )
            admin.execute(psycopg.sql.SQL("DROP ROLE IF EXISTS {}").format(
                psycopg.sql.Identifier(login_role)
            ))
            admin.execute(psypsql.sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                psypsql.sql.Identifier(schema)
            ))


def _begin(
    repository, *, key="stage-1", request=None, lease_seconds=120,
    job_id="job-a", worker_id="worker-a",
):
    return repository.begin(
        tenant_id="tenant-a", project_id="project-a", job_id=job_id, worker_id=worker_id,
        operation="gazette.route.reconstruct", stage="source_acquisition",
        idempotency_key=key,
        request=request or {"route_id": "GN16879-01", "direction": "outbound"},
        lease_seconds=lease_seconds,
    )


def test_first_execution_and_completed_replay(ledger):
    repository, _ = ledger
    first = _begin(repository)
    assert first["status"] == "in_progress" and first["replayed"] is False
    completed = repository.complete(
        effect_id=first["effect_id"], execution_token=first["execution_token"],
        job_id="job-a", worker_id="worker-a", result={"artifact_id": "artifact-1", "run_id": "run-1"},
    )
    assert completed["status"] == "succeeded"
    replay = _begin(repository)
    assert replay["status"] == "succeeded" and replay["replayed"] is True
    assert replay["result"] == {"artifact_id": "artifact-1", "run_id": "run-1"}


def test_effect_mutations_are_bound_to_the_original_job_and_worker(ledger):
    repository, _ = ledger
    first = _begin(repository)
    with pytest.raises(StageEffectError, match="heartbeat rejected"):
        repository.heartbeat(
            effect_id=first["effect_id"], execution_token=first["execution_token"],
            job_id="job-a", worker_id="worker-b",
        )
    with pytest.raises(StageEffectError, match="cannot be completed"):
        repository.complete(
            effect_id=first["effect_id"], execution_token=first["execution_token"],
            job_id="job-a", worker_id="worker-b", result={"forged": True},
        )
    with pytest.raises(StageEffectError, match="not owned"):
        repository.require_reconciliation(
            effect_id=first["effect_id"], execution_token=first["execution_token"],
            job_id="job-a", worker_id="worker-b", reason="forged",
        )


def test_same_key_with_changed_payload_conflicts(ledger):
    repository, _ = ledger
    _begin(repository)
    with pytest.raises(StageEffectConflict):
        _begin(repository, request={"route_id": "GN16879-02", "direction": "outbound"})


def test_effect_idempotency_key_cannot_be_rebound_to_another_worker(ledger):
    repository, _ = ledger
    _begin(repository)
    with pytest.raises(StageEffectError, match="different Job or worker"):
        _begin(repository, worker_id="worker-b")


def test_effect_must_reference_an_existing_parent_job(ledger):
    repository, _ = ledger
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        _begin(repository, job_id="job-not-registered")


def test_concurrent_duplicate_cannot_start_second_execution(ledger):
    repository, _ = ledger
    first = _begin(repository)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_begin, repository), pool.submit(_begin, repository)]
    for future in futures:
        with pytest.raises(StageEffectInProgress):
            future.result()
    assert first["status"] == "in_progress"


def test_expired_effect_is_quarantined_not_reexecuted(ledger):
    repository, connect = ledger
    first = _begin(repository, lease_seconds=5)
    with connect() as conn:
        conn.execute(
            "UPDATE foundry_stage_effects SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE effect_id=%s",
            (first["effect_id"],),
        )
    with pytest.raises(StageEffectReconciliationRequired):
        _begin(repository)
    state = repository.get(
        tenant_id="tenant-a", project_id="project-a", effect_id=first["effect_id"]
    )
    assert state["status"] == "reconciliation_required"
    assert state["reconciliation_reason"] == "execution_lease_expired"
    with pytest.raises(StageEffectReconciliationRequired):
        _begin(repository)


def test_expired_execution_cannot_commit_result(ledger):
    repository, connect = ledger
    first = _begin(repository)
    with connect() as conn:
        conn.execute(
            "UPDATE foundry_stage_effects SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE effect_id=%s",
            (first["effect_id"],),
        )
    with pytest.raises(StageEffectError, match="lease expired"):
        repository.complete(
            effect_id=first["effect_id"], execution_token=first["execution_token"],
            job_id="job-a", worker_id="worker-a", result={"artifact_id": "must-not-commit"},
        )


def test_uncertain_provider_failure_requires_reconciliation(ledger):
    repository, _ = ledger
    first = _begin(repository)
    state = repository.require_reconciliation(
        effect_id=first["effect_id"], execution_token=first["execution_token"],
        job_id="job-a", worker_id="worker-a", reason="provider_response_lost",
    )
    assert state["status"] == "reconciliation_required"
    with pytest.raises(StageEffectReconciliationRequired):
        _begin(repository)


def test_live_effect_lease_can_be_heartbeated_but_not_resurrected(ledger):
    repository, connect = ledger
    first = _begin(repository, lease_seconds=5)
    renewed = repository.heartbeat(
        effect_id=first["effect_id"], execution_token=first["execution_token"],
        job_id="job-a", worker_id="worker-a", lease_seconds=30,
    )
    assert renewed["lease_expires_at"] > first["lease_expires_at"]
    with connect() as conn:
        conn.execute(
            "UPDATE foundry_stage_effects SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE effect_id=%s",
            (first["effect_id"],),
        )
    with pytest.raises(StageEffectError, match="heartbeat rejected"):
        repository.heartbeat(
            effect_id=first["effect_id"], execution_token=first["execution_token"],
            job_id="job-a", worker_id="worker-a"
        )


def test_reconciliation_can_publish_verified_existing_result_and_replay(ledger):
    repository, _ = ledger
    first = _begin(repository)
    repository.require_reconciliation(
        effect_id=first["effect_id"], execution_token=first["execution_token"],
        job_id="job-a", worker_id="worker-a", reason="provider_response_lost",
    )
    resolved = repository.resolve_reconciliation(
        tenant_id="tenant-a", project_id="project-a", effect_id=first["effect_id"],
        reconciler_id="operator:reviewer-7",
        evidence={"method": "provider_lookup", "reference": "provider-request-abc"},
        result={"artifact_id": "artifact-existing", "run_id": "run-existing"},
    )
    assert resolved["status"] == "succeeded"
    assert resolved["resolved_by"] == "operator:reviewer-7"
    assert resolved["reconciliation_evidence"] == {
        "method": "provider_lookup", "reference": "provider-request-abc"
    }
    replay = _begin(repository)
    assert replay["replayed"] is True
    assert replay["result"] == {
        "artifact_id": "artifact-existing", "run_id": "run-existing"
    }


def test_reconciliation_cannot_cross_tenant_or_resolve_twice(ledger):
    repository, _ = ledger
    first = _begin(repository)
    repository.require_reconciliation(
        effect_id=first["effect_id"], execution_token=first["execution_token"],
        job_id="job-a", worker_id="worker-a", reason="uncertain",
    )
    with pytest.raises(StageEffectError, match="not awaiting reconciliation"):
        repository.resolve_reconciliation(
            tenant_id="tenant-b", project_id="project-a", effect_id=first["effect_id"],
            reconciler_id="operator:reviewer-7",
            evidence={"method": "manual", "reference": "ticket-1"},
            result={"artifact_id": "artifact-1"},
        )
    repository.resolve_reconciliation(
        tenant_id="tenant-a", project_id="project-a", effect_id=first["effect_id"],
        reconciler_id="operator:reviewer-7",
        evidence={"method": "manual", "reference": "ticket-1"},
        result={"artifact_id": "artifact-1"},
    )
    with pytest.raises(StageEffectError, match="not awaiting reconciliation"):
        repository.resolve_reconciliation(
            tenant_id="tenant-a", project_id="project-a", effect_id=first["effect_id"],
            reconciler_id="operator:reviewer-8",
            evidence={"method": "manual", "reference": "ticket-2"},
            result={"artifact_id": "artifact-2"},
        )
