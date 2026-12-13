from __future__ import annotations

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from tessellatum_foundry.execution.jobs import JobStateError, PostgresJobRepository

_DSN = os.environ.get("FOUNDRY_POSTGIS_DSN")
pytestmark = pytest.mark.skipif(not _DSN, reason="FOUNDRY_POSTGIS_DSN is not configured")


@pytest.fixture
def job_repository():
    schema = "job_test_" + uuid.uuid4().hex
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')

    def connect():
        return psycopg.connect(
            _DSN,
            row_factory=dict_row,
            options=f"-c search_path={schema}",
        )

    migration = Path(__file__).resolve().parents[2] / "migrations" / "0001_durable_jobs.sql"
    with connect() as conn:
        conn.execute(migration.read_text(encoding="utf-8"))

    try:
        yield PostgresJobRepository(connect), connect
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')


def _create(repository, *, key="request-1", request=None):
    return repository.create(
        tenant_id="tenant-a",
        project_id="project-a",
        operation="gazette.route.reconstruct",
        idempotency_key=key,
        request=request or {"route_id": "GN16879-01", "direction": "outbound"},
    )


def test_migration_creates_job_and_event_tables(job_repository):
    repository, connect = job_repository
    job, created = _create(repository)
    assert created is True
    assert job["status"] == "queued"
    with connect() as conn:
        tables = {
            row["tablename"]
            for row in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname=current_schema()"
            ).fetchall()
        }
    assert {"foundry_jobs", "foundry_job_events"} <= tables


def test_idempotency_returns_existing_job_and_rejects_changed_payload(job_repository):
    repository, _ = job_repository
    first, created = _create(repository)
    second, created_again = _create(repository)
    assert created is True
    assert created_again is False
    assert second["job_id"] == first["job_id"]

    with pytest.raises(JobStateError, match="different request"):
        _create(repository, request={"route_id": "GN16879-02"})


def test_job_reads_and_event_history_are_owner_scoped(job_repository):
    repository, _ = job_repository
    job, _ = _create(repository)
    assert [event["event_type"] for event in repository.list_events(
        tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"]
    )] == ["job_queued"]

    with pytest.raises(FileNotFoundError):
        repository.get(tenant_id="tenant-b", project_id="project-a", job_id=job["job_id"])
    with pytest.raises(FileNotFoundError):
        repository.list_events(
            tenant_id="tenant-b", project_id="project-a", job_id=job["job_id"]
        )


def test_expired_lease_is_requeued_and_checkpoint_is_preserved(job_repository):
    repository, connect = job_repository
    job, _ = _create(repository)
    claimed = repository.claim(worker_id="worker-1", lease_seconds=5)
    assert claimed["job_id"] == job["job_id"]
    repository.transition(
        tenant_id="tenant-a",
        project_id="project-a",
        job_id=job["job_id"],
        expected_status="running",
        new_status="waiting_for_review",
        event_type="review_required",
        worker_id="worker-1",
        stage="gazette_review",
        checkpoint={"review_queue_artifact": "artifact:queue:v1"},
    )
    # Resume the paused Job, then simulate a worker crash after a checkpoint.
    repository.transition(
        tenant_id="tenant-a",
        project_id="project-a",
        job_id=job["job_id"],
        expected_status="waiting_for_review",
        new_status="queued",
        event_type="review_completed",
        stage="resumed",
    )
    repository.claim(worker_id="worker-2", lease_seconds=5)
    with connect() as conn:
        conn.execute(
            "UPDATE foundry_jobs SET lease_expires_at=now()-interval '1 second' WHERE job_id=%s",
            (job["job_id"],),
        )

    recovered = repository.recover_expired_leases()
    assert recovered == [job["job_id"]]
    current = repository.get(tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"])
    assert current["status"] == "queued"
    assert current["attempt"] == 2
    assert current["checkpoint"] == {"review_queue_artifact": "artifact:queue:v1"}
    assert [event["event_type"] for event in repository.list_events(
        tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"]
    )][-1] == "job_lease_expired_requeued"


def test_worker_checkpoint_commit_and_budget_yield_release_lease(job_repository):
    repository, _ = job_repository
    job, _ = _create(repository)
    claimed = repository.claim(worker_id="worker-stage-1", lease_seconds=30)
    assert claimed["job_id"] == job["job_id"]

    checkpointed = repository.transition(
        tenant_id="tenant-a",
        project_id="project-a",
        job_id=job["job_id"],
        expected_status="running",
        new_status="running",
        event_type="job_stage_completed",
        worker_id="worker-stage-1",
        stage="source_acquisition",
        checkpoint={"roads_artifact": {"artifact_id": "osm-roads", "version": "1.0.0"}},
        run_ids=["run:route-candidate"],
    )
    assert checkpointed["status"] == "running"
    assert checkpointed["checkpoint"]["roads_artifact"]["artifact_id"] == "osm-roads"

    yielded = repository.transition(
        tenant_id="tenant-a",
        project_id="project-a",
        job_id=job["job_id"],
        expected_status="running",
        new_status="queued",
        event_type="job_yielded",
        worker_id="worker-stage-1",
        stage="source_acquisition",
        checkpoint=checkpointed["checkpoint"],
        run_ids=checkpointed["run_ids"],
    )
    assert yielded["status"] == "queued"
    assert yielded["worker_id"] is None
    assert yielded["lease_expires_at"] is None

    resumed = repository.claim(worker_id="worker-stage-2", lease_seconds=30)
    assert resumed["job_id"] == job["job_id"]
    assert resumed["checkpoint"] == checkpointed["checkpoint"]
    assert resumed["run_ids"] == ["run:route-candidate"]


def test_only_one_worker_can_claim_a_queued_job(job_repository):
    repository, _ = job_repository
    job, _ = _create(repository)
    barrier = threading.Barrier(2)

    def claim(worker_id):
        barrier.wait(timeout=5)
        return PostgresJobRepository(job_repository[1]).claim(worker_id=worker_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, ("worker-a", "worker-b")))

    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    assert winners[0]["job_id"] == job["job_id"]


def test_expired_or_wrong_worker_cannot_heartbeat_or_transition(job_repository):
    repository, connect = job_repository
    job, _ = _create(repository)
    repository.claim(worker_id="worker-a", lease_seconds=5)

    with pytest.raises(JobStateError, match="owned by another worker"):
        repository.heartbeat(
            tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"],
            worker_id="worker-b",
        )

    with connect() as conn:
        conn.execute(
            "UPDATE foundry_jobs SET lease_expires_at=now()-interval '1 second' WHERE job_id=%s",
            (job["job_id"],),
        )
    with pytest.raises(JobStateError, match="expired"):
        repository.transition(
            tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"],
            expected_status="running", new_status="failed", event_type="job_failed",
            worker_id="worker-a",
        )


def test_terminal_jobs_cannot_be_transitioned_again(job_repository):
    repository, _ = job_repository
    job, _ = _create(repository)
    repository.transition(
        tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"],
        expected_status="queued", new_status="cancelled", event_type="job_cancelled",
    )
    with pytest.raises(JobStateError, match="Terminal Jobs are immutable"):
        repository.transition(
            tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"],
            expected_status="cancelled", new_status="queued", event_type="retry",
        )

def test_gazette_review_resume_is_atomic_and_requires_exact_queue_snapshot(job_repository):
    repository, _ = job_repository
    job, _ = _create(repository)
    claimed = repository.claim(worker_id="review-worker", lease_seconds=30)
    assert claimed["job_id"] == job["job_id"]
    queue = {"artifact_id": "road-queue", "version": "1.0.0", "checksum": "queue-sha"}
    repository.transition(
        tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"],
        expected_status="running", new_status="waiting_for_review",
        event_type="job_waiting_for_review", worker_id="review-worker",
        stage="road_review",
        checkpoint={
            "route_id": "GN16879-01", "direction": "outbound",
            "waiting_at_stage": "road_review", "road_review_queue": queue,
        },
    )
    with pytest.raises(JobStateError, match="exact paused queue snapshot"):
        repository.resume_after_gazette_review(
            tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"],
            queue_artifact={**queue, "checksum": "stale"},
            decision_artifact={"artifact_id": "decision", "version": "1.0.0", "checksum": "decision-sha"},
            reviewer_subject="issuer|analyst",
        )

    resumed = repository.resume_after_gazette_review(
        tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"],
        queue_artifact=queue,
        decision_artifact={"artifact_id": "decision", "version": "1.0.0", "checksum": "decision-sha"},
        reviewer_subject="issuer|analyst",
    )
    assert resumed["status"] == "queued"
    assert resumed["checkpoint"]["road_review_decision"]["artifact_id"] == "decision"
    assert resumed["checkpoint"]["next_stage"] == "place_review"
    assert resumed["worker_id"] is None
    events = repository.list_events(
        tenant_id="tenant-a", project_id="project-a", job_id=job["job_id"]
    )
    assert events[-1]["event_type"] == "job_review_resumed"


def test_job_event_history_rejects_update_and_delete(job_repository):
    repository, connect = job_repository
    job, _ = _create(repository)
    with connect() as conn:
        with conn.transaction():
            with pytest.raises(psycopg.Error, match="append-only"):
                conn.execute(
                    "UPDATE foundry_job_events SET event_type='rewritten' WHERE job_id=%s",
                    (job["job_id"],),
                )
        with conn.transaction():
            with pytest.raises(psycopg.Error, match="append-only"):
                conn.execute(
                    "DELETE FROM foundry_job_events WHERE job_id=%s",
                    (job["job_id"],),
                )
        with conn.transaction():
            with pytest.raises(psycopg.Error, match="append-only"):
                conn.execute("TRUNCATE foundry_job_events")


def test_receiver_lookup_returns_scope_only_for_active_lease_owner(job_repository):
    repository, connect = job_repository
    job, _ = _create(repository)
    repository.claim(worker_id="worker-authorized", lease_seconds=30)

    resolved = repository.get_claimed_job(
        job_id=job["job_id"], worker_id="worker-authorized"
    )
    assert resolved["tenant_id"] == "tenant-a"
    assert resolved["project_id"] == "project-a"

    with pytest.raises(FileNotFoundError, match="active Job claim"):
        repository.get_claimed_job(job_id=job["job_id"], worker_id="worker-other")

    with connect() as conn:
        conn.execute(
            "UPDATE foundry_jobs SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE job_id=%s",
            (job["job_id"],),
        )
    with pytest.raises(FileNotFoundError, match="active Job claim"):
        repository.get_claimed_job(
            job_id=job["job_id"], worker_id="worker-authorized"
        )
