from __future__ import annotations

from copy import deepcopy

import pytest

from tessellatum_foundry.execution.job_worker import (
    JobOperationRegistry,
    JobStep,
    JobWorker,
)
from tessellatum_foundry.execution.jobs import JobStateError, _ALLOWED, _TERMINAL, _canonical_json


def test_job_request_checksum_input_is_canonical():
    assert _canonical_json({"b": 2, "a": 1}) == _canonical_json({"a": 1, "b": 2})


def test_review_pause_is_not_a_terminal_run_state():
    assert "waiting_for_review" in _ALLOWED["running"]
    assert "queued" in _ALLOWED["waiting_for_review"]
    assert _TERMINAL == {"succeeded", "failed", "cancelled"}


def test_job_state_error_is_domain_error():
    assert issubclass(JobStateError, RuntimeError)


class MemoryRepository:
    def __init__(self, job):
        self.job = deepcopy(job)
        self.events = []

    def claim(self, *, worker_id, lease_seconds=60):
        if self.job["status"] != "queued":
            return None
        self.job.update(status="running", worker_id=worker_id)
        return deepcopy(self.job)

    def heartbeat(self, *, tenant_id, project_id, job_id, worker_id, lease_seconds=60):
        assert self.job["worker_id"] == worker_id
        assert self.job["status"] == "running"
        return deepcopy(self.job)

    def transition(self, **kwargs):
        assert self.job["status"] == kwargs["expected_status"]
        assert self.job["tenant_id"] == kwargs["tenant_id"]
        assert self.job["project_id"] == kwargs["project_id"]
        assert kwargs["new_status"] in _ALLOWED[kwargs["expected_status"]]
        self.job.update(
            status=kwargs["new_status"],
            stage=kwargs.get("stage") or self.job.get("stage"),
            checkpoint=kwargs.get("checkpoint") or self.job.get("checkpoint"),
            run_ids=kwargs.get("run_ids") or self.job.get("run_ids", []),
            artifact_refs=kwargs.get("artifact_refs") or self.job.get("artifact_refs", []),
            worker_id=None if kwargs["new_status"] != "running" else self.job["worker_id"],
            error=kwargs.get("error"),
        )
        self.events.append(kwargs["event_type"])
        return deepcopy(self.job)


class SequenceOperation:
    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.seen_checkpoints = []

    def advance(self, job, checkpoint, context):
        self.seen_checkpoints.append(deepcopy(checkpoint))
        index = checkpoint.get("step", 0)
        outcome, next_checkpoint = self.outcomes[index]
        return JobStep(
            stage=f"stage-{index + 1}",
            outcome=outcome,
            checkpoint=next_checkpoint,
            run_ids=(f"run-{index + 1}",),
            artifact_refs=({"artifact_id": f"artifact-{index + 1}", "version": "1.0.0"},),
            detail={"stage_index": index},
        )


def queued_job():
    return {
        "job_id": "job:one",
        "tenant_id": "tenant-a",
        "project_id": "project-a",
        "operation": "gazette.route.reconstruct",
        "status": "queued",
        "checkpoint": {},
        "run_ids": [],
        "artifact_refs": [],
    }


def test_worker_persists_checkpoint_and_yields_at_step_budget():
    repository = MemoryRepository(queued_job())
    operation = SequenceOperation([
        ("continue", {"step": 1}),
        ("succeeded", {"step": 2}),
    ])
    registry = JobOperationRegistry()
    registry.register("gazette.route.reconstruct", operation)

    first = JobWorker(
        repository=repository, operations=registry, worker_id="worker-a",
        max_steps_per_claim=1,
    ).run_once()

    assert first["status"] == "queued"
    assert first["checkpoint"] == {"step": 1}
    assert first["run_ids"] == ["run-1"]
    assert repository.events == ["job_yielded"]

    second = JobWorker(
        repository=repository, operations=registry, worker_id="worker-b",
        max_steps_per_claim=2,
    ).run_once()

    assert second["status"] == "succeeded"
    assert second["checkpoint"] == {"step": 2}
    assert second["run_ids"] == ["run-1", "run-2"]
    assert len(second["artifact_refs"]) == 2
    assert operation.seen_checkpoints == [{}, {"step": 1}]


def test_worker_pauses_for_human_review_and_releases_lease():
    repository = MemoryRepository(queued_job())
    operation = SequenceOperation([("waiting_for_review", {"review_queue": "artifact:review"})])
    registry = JobOperationRegistry()
    registry.register("gazette.route.reconstruct", operation)

    result = JobWorker(
        repository=repository, operations=registry, worker_id="worker-a"
    ).run_once()

    assert result["status"] == "waiting_for_review"
    assert result["worker_id"] is None
    assert repository.events == ["job_waiting_for_review"]


def test_worker_records_safe_failure_without_exception_message():
    repository = MemoryRepository(queued_job())

    class FailingOperation:
        def advance(self, job, checkpoint, context):
            raise RuntimeError("provider token=super-secret")

    registry = JobOperationRegistry()
    registry.register("gazette.route.reconstruct", FailingOperation())
    result = JobWorker(
        repository=repository, operations=registry, worker_id="worker-a"
    ).run_once()

    assert result["status"] == "failed"
    assert result["error"] == {
        "code": "operation_failed",
        "exception_type": "RuntimeError",
    }
    assert "super-secret" not in str(result)
    assert repository.events == ["job_failed"]


def test_operation_registry_rejects_duplicate_names():
    registry = JobOperationRegistry()
    operation = SequenceOperation([])
    registry.register("op", operation)
    with pytest.raises(ValueError):
        registry.register("op", operation)


def test_job_step_rejects_non_json_checkpoint():
    with pytest.raises(TypeError):
        JobStep(stage="bad", outcome="continue", checkpoint={"x": object()})
