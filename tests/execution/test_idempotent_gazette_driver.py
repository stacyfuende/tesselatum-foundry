from __future__ import annotations

import pytest

from tessellatum_foundry.execution.gazette_route_operation import GazetteStageResult
from tessellatum_foundry.execution.idempotent_gazette_driver import (
    IdempotentGazetteRouteStageDriver,
)


class FakeLedger:
    def __init__(self):
        self.intent = {
            "effect_id": "effect:one",
            "execution_token": "token-one",
            "replayed": False,
        }
        self.completed = None
        self.reconciliation = None
        self.heartbeats = 0

    def begin(self, **kwargs):
        self.begin_args = kwargs
        return self.intent

    def complete(self, **kwargs):
        self.completed = kwargs
        return {"status": "succeeded"}

    def heartbeat(self, **kwargs):
        self.heartbeats += 1
        return {"status": "in_progress"}

    def require_reconciliation(self, **kwargs):
        self.reconciliation = kwargs
        return {"status": "reconciliation_required"}


class FakeContext:
    job = {"tenant_id": "tenant-a", "project_id": "project-a", "job_id": "job-a"}
    worker_id = "worker-a"

    def __init__(self):
        self.heartbeats = 0

    def heartbeat(self):
        self.heartbeats += 1
        return self.job


class FakeDriver:
    def __init__(self, result=None, error=None):
        self.calls = 0
        self.result = result or GazetteStageResult(
            outcome="continue", checkpoint_updates={"artifact": "artifact:1"}
        )
        self.error = error

    def execute(self, **kwargs):
        self.calls += 1
        kwargs["context"].heartbeat()
        if self.error:
            raise self.error
        return self.result


def test_stage_effect_scope_comes_from_trusted_job_and_result_is_persisted():
    ledger, context, driver = FakeLedger(), FakeContext(), FakeDriver()
    guarded = IdempotentGazetteRouteStageDriver(driver, ledger)

    result = guarded.execute(
        stage="source_acquisition", request={"route_id": "GN16879-01"},
        checkpoint={"next_stage": "source_acquisition"}, context=context,
    )

    assert result == driver.result
    assert ledger.begin_args["tenant_id"] == "tenant-a"
    assert ledger.begin_args["project_id"] == "project-a"
    assert ledger.begin_args["job_id"] == "job-a"
    assert ledger.begin_args["worker_id"] == "worker-a"
    assert ledger.begin_args["idempotency_key"] == "job-a:source_acquisition"
    assert ledger.completed["result"]["checkpoint_updates"] == {"artifact": "artifact:1"}
    assert ledger.heartbeats == 1
    assert context.heartbeats == 1


def test_replayed_effect_returns_cached_result_without_calling_driver():
    ledger, context, driver = FakeLedger(), FakeContext(), FakeDriver()
    ledger.intent = {
        "replayed": True,
        "result": {
            "outcome": "continue",
            "checkpoint_updates": {"cached": True},
            "artifact_refs": [],
            "run_ids": [],
            "detail": {},
        },
    }
    guarded = IdempotentGazetteRouteStageDriver(driver, ledger)

    result = guarded.execute(
        stage="source_acquisition", request={}, checkpoint={}, context=context
    )

    assert result.checkpoint_updates == {"cached": True}
    assert driver.calls == 0
    assert ledger.completed is None


def test_ambiguous_http_failure_is_quarantined_not_retried():
    ledger, context = FakeLedger(), FakeContext()
    driver = FakeDriver(error=TimeoutError("request timed out"))
    guarded = IdempotentGazetteRouteStageDriver(driver, ledger)

    with pytest.raises(TimeoutError):
        guarded.execute(
            stage="source_acquisition", request={}, checkpoint={}, context=context
        )

    assert ledger.reconciliation["effect_id"] == "effect:one"
    assert ledger.reconciliation["reason"] == "gazette_stage_http_outcome_uncertain"
    assert ledger.completed is None


def test_missing_trusted_job_scope_fails_before_ledger_or_driver():
    ledger, driver = FakeLedger(), FakeDriver()
    context = type("Context", (), {"job": {"job_id": "job-a"}})()
    guarded = IdempotentGazetteRouteStageDriver(driver, ledger)

    with pytest.raises(ValueError, match="Trusted tenant"):
        guarded.execute(
            stage="source_acquisition", request={}, checkpoint={}, context=context
        )

    assert not hasattr(ledger, "begin_args")
    assert driver.calls == 0
