from __future__ import annotations

import pytest

from tessellatum_foundry.execution.jobs import JobStateError, WorkerJobRepository
from tessellatum_foundry.execution.stage_effects import (
    StageEffectError, WorkerStageEffectLedger,
)


class FakeJobs:
    def __init__(self):
        self.calls = []

    def claim_authenticated(self, **kwargs):
        self.calls.append(("claim_authenticated", kwargs))
        return {"job_id": "job-a"}

    def heartbeat_authenticated(self, **kwargs):
        self.calls.append(("heartbeat_authenticated", kwargs))
        return {"job_id": kwargs["job_id"]}

    def transition_authenticated(self, **kwargs):
        self.calls.append(("transition_authenticated", kwargs))
        return {"job_id": kwargs["job_id"]}

    def get_claimed_job(self, **kwargs):
        self.calls.append(("get_claimed_job", kwargs))
        return {"job_id": kwargs["job_id"]}


class FakeEffects:
    def __init__(self):
        self.calls = []

    def begin(self, **kwargs):
        self.calls.append(("begin", kwargs))
        return {"effect_id": "effect-a"}

    def heartbeat(self, **kwargs):
        self.calls.append(("heartbeat", kwargs))
        return {"effect_id": kwargs["effect_id"]}

    def complete(self, **kwargs):
        self.calls.append(("complete", kwargs))
        return {"effect_id": kwargs["effect_id"]}

    def require_reconciliation(self, **kwargs):
        self.calls.append(("require_reconciliation", kwargs))
        return {"effect_id": kwargs["effect_id"]}

    def resolve_reconciliation(self, **kwargs):
        raise AssertionError("Worker capability must not expose reconciliation resolution.")


def test_worker_job_repository_exposes_only_worker_operations():
    jobs = FakeJobs()
    worker = WorkerJobRepository(jobs, worker_id="worker-a")
    assert worker.claim(worker_id="worker-a") == {"job_id": "job-a"}
    assert jobs.calls[0] == ("claim_authenticated", {})
    assert worker.heartbeat(
        tenant_id="forged-tenant", project_id="forged-project",
        job_id="job-a", worker_id="worker-a",
    ) == {"job_id": "job-a"}
    assert jobs.calls[1] == ("heartbeat_authenticated", {"job_id": "job-a", "lease_seconds": 60})
    assert worker.get_claimed_job(job_id="job-a", worker_id="worker-a") == {"job_id": "job-a"}
    assert not hasattr(worker, "create")
    assert not hasattr(worker, "resume_after_gazette_review")
    assert not hasattr(worker, "recover_expired_leases")
    with pytest.raises(JobStateError, match="does not match"):
        worker.claim(worker_id="worker-b")
    assert worker.transition(
        worker_id="worker-a", expected_status="running", new_status="succeeded",
        event_type="job_succeeded", job_id="job-a", tenant_id="forged-tenant",
        project_id="forged-project", worker_id="worker-a", stage="report",
    ) == {"job_id": "job-a"}
    assert jobs.calls[2] == (
        "transition_authenticated",
        {
            "job_id": "job-a", "new_status": "succeeded",
            "event_type": "job_succeeded", "stage": "report",
            "checkpoint": None, "run_ids": None, "artifact_refs": None,
            "error": None, "detail": None,
        },
    )
    with pytest.raises(JobStateError, match="active running claim"):
        worker.transition(
            worker_id="worker-a", expected_status="waiting_for_review",
            new_status="queued", job_id="job-a",
        )


def test_worker_stage_effect_ledger_excludes_analyst_reconciliation():
    ledger = FakeEffects()
    worker = WorkerStageEffectLedger(ledger, worker_id="worker-a")
    assert worker.begin(
        worker_id="worker-a", job_id="job-a",
        operation="gazette.route.reconstruct", stage="source_acquisition",
    ) == {"effect_id": "effect-a"}
    assert not hasattr(worker, "resolve_reconciliation")
    with pytest.raises(StageEffectError, match="does not match"):
        worker.begin(
            worker_id="worker-b", job_id="job-a",
            operation="gazette.route.reconstruct", stage="source_acquisition",
        )
    with pytest.raises(StageEffectError, match="outside this worker capability"):
        worker.begin(
            worker_id="worker-a", job_id="job-a",
            operation="other.operation", stage="source_acquisition",
        )


def test_gateway_stage_effect_capability_uses_its_separate_namespace():
    ledger = FakeEffects()
    gateway = WorkerStageEffectLedger(
        ledger, worker_id="worker-a",
        operation="gazette.route.reconstruct.gateway",
    )
    assert gateway.begin(
        tenant_id="tenant-a", project_id="project-a",
        job_id="job-a", worker_id="worker-a",
        operation="gazette.route.reconstruct.gateway",
        stage="validation", idempotency_key="job-a:validation",
        request={"gateway": True},
    ) == {"effect_id": "effect-a"}
    assert ledger.calls[0][1]["operation"] == "gazette.route.reconstruct.gateway"
    assert not hasattr(gateway, "resolve_reconciliation")


def test_worker_stage_effect_facade_rejects_unregistered_operation_namespace():
    with pytest.raises(ValueError, match="outside the Gazette stage-effect capabilities"):
        WorkerStageEffectLedger(
            FakeEffects(), worker_id="worker-a", operation="arbitrary.operation"
        )
