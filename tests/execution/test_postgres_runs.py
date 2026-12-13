from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from tessellatum_foundry.execution.postgres_runs import PostgresRunRepository
from tessellatum_foundry.execution.runs import RunStateError
from tessellatum_foundry.storage.artifacts import utc_timestamp

_DSN = os.environ.get("FOUNDRY_POSTGIS_DSN")
pytestmark = pytest.mark.skipif(_DSN is None, reason="FOUNDRY_POSTGIS_DSN is not configured")
_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def run_repositories():
    schema = "run_repo_test_" + uuid.uuid4().hex
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')

    def connect():
        return psycopg.connect(
            _DSN,
            row_factory=dict_row,
            options=f"-c search_path={schema}",
        )

    migration = _ROOT / "migrations" / "0005_tenant_scoped_runs.sql"
    with connect() as conn:
        conn.execute(migration.read_text(encoding="utf-8"))

    try:
        yield (
            PostgresRunRepository(connect, tenant_id="tenant-a", project_id="project-a"),
            PostgresRunRepository(connect, tenant_id="tenant-a", project_id="project-b"),
            connect,
        )
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')


def _create(repository, run_id="run:one"):
    return repository.create_queued_run(
        run_id=run_id,
        cell={"cell_id": "buffer-buildings", "version": "1.0.0"},
        capability={"capability_id": "vector.buffer", "version": "1.0.0"},
        input_snapshots=[{
            "input_port": "features",
            "artifact": {"artifact_id": "dataset.buildings", "version": "1.0.0"},
            "checksum": "a" * 64,
        }],
        normalized_parameters={"distance": 100, "unit": "metre"},
    )


def test_postgres_run_repository_persists_lifecycle_and_append_only_events(run_repositories):
    repository, _, connect = run_repositories
    queued = _create(repository)
    assert queued["creation_sequence"] > 0
    assert [event["event_type"] for event in queued["events"]] == ["run_queued"]

    running = repository.transition(
        queued["run_id"],
        expected_status="queued",
        new_status="running",
        fields={
            "started_at": utc_timestamp(),
            "worker": {"worker_id": "worker-1", "worker_type": "remote"},
            "implementation": {
                "implementation_id": "buffer-shapely",
                "version": "1.0.0",
                "manifest_checksum": "b" * 64,
            },
            "runtime_image_digest": "sha256:" + "c" * 64,
        },
        event_type="worker_started",
    )
    failed = repository.transition(
        queued["run_id"],
        expected_status="running",
        new_status="failed",
        fields={
            "finished_at": utc_timestamp(),
            "error": {"code": "test.failure", "message": "Expected test failure."},
        },
        event_type="run_failed",
    )

    assert running["status"] == "running"
    assert failed["status"] == "failed"
    assert [event["event_type"] for event in failed["events"]] == [
        "run_queued", "worker_started", "run_failed"
    ]
    assert repository.get_run(queued["run_id"]) == failed

    with pytest.raises(RunStateError, match="Terminal Run"):
        repository.transition(
            queued["run_id"],
            expected_status="failed",
            new_status="running",
            event_type="invalid_reopen",
        )

    with connect() as conn:
        with conn.transaction():
            conn.execute(
                "SELECT set_config('foundry.tenant_id','tenant-a',true), "
                "set_config('foundry.project_id','project-a',true)"
            )
            with pytest.raises(psycopg.Error, match="append-only"):
                conn.execute(
                    "UPDATE foundry_run_events SET event_type='rewritten' WHERE run_id=%s",
                    (queued["run_id"],),
                )


def test_postgres_run_repository_is_bound_to_tenant_and_project(run_repositories):
    first, second, _ = run_repositories
    _create(first, "run:shared-id")
    _create(second, "run:shared-id")

    assert first.get_run("run:shared-id")["run_id"] == "run:shared-id"
    assert second.get_run("run:shared-id")["run_id"] == "run:shared-id"
    assert len(first.list_runs()) == 1
    assert len(second.list_runs()) == 1

    with pytest.raises(FileNotFoundError):
        PostgresRunRepository(
            first._connect, tenant_id="tenant-b", project_id="project-a"
        ).get_run("run:shared-id")


def test_postgres_validation_reports_are_immutable_and_scoped(run_repositories):
    first, second, _ = run_repositories
    report_path = _ROOT / "tests" / "fixtures" / "valid" / "validation-report.valid.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert first.save_validation_report(report) == report
    assert first.save_validation_report(report) == report
    with pytest.raises(RunStateError, match="different content"):
        first.save_validation_report({**report, "summary": "different"})

    with pytest.raises(FileNotFoundError):
        second.get_validation_report(report["report_id"])
    assert first.get_validation_report(report["report_id"]) == report
