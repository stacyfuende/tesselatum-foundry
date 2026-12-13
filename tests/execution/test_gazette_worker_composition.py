from __future__ import annotations

import pytest

from tessellatum_foundry.execution.gazette_route_http_driver import (
    HttpGazetteRouteStageDriver,
)
from tessellatum_foundry.execution.gazette_route_operation import GazetteRouteOperation
from tessellatum_foundry.execution.gazette_worker import create_gazette_job_worker
from tessellatum_foundry.execution.idempotent_gazette_driver import (
    IdempotentGazetteRouteStageDriver,
)
from tessellatum_foundry.execution.job_worker import JobWorker


class FakeRepository:
    pass


class FakeLedger:
    pass


class FakeClient:
    pass


def test_composition_registers_only_guarded_gazette_operation():
    worker = create_gazette_job_worker(
        repository=FakeRepository(),
        stage_effect_ledger=FakeLedger(),
        route_api_client=FakeClient(),
        worker_id="gazette-worker-a",
        lease_seconds=180,
        max_steps_per_claim=2,
    )

    assert isinstance(worker, JobWorker)
    assert worker.worker_id == "gazette-worker-a"
    assert worker.lease_seconds == 180
    assert worker.max_steps_per_claim == 2
    operation = worker.operations.require("gazette.route.reconstruct")
    assert isinstance(operation, GazetteRouteOperation)
    assert isinstance(operation.driver, IdempotentGazetteRouteStageDriver)
    assert operation.driver.lease_seconds == 180
    assert isinstance(operation.driver.driver, HttpGazetteRouteStageDriver)
    assert operation.driver.ledger.__class__ is FakeLedger


@pytest.mark.parametrize("missing", ["repository", "stage_effect_ledger", "route_api_client"])
def test_composition_rejects_missing_trusted_dependencies(missing):
    values = {
        "repository": FakeRepository(),
        "stage_effect_ledger": FakeLedger(),
        "route_api_client": FakeClient(),
        "worker_id": "worker-a",
    }
    values[missing] = None
    with pytest.raises(ValueError, match="required"):
        create_gazette_job_worker(**values)


@pytest.mark.parametrize("worker_id", ["", "  ", None])
def test_composition_requires_worker_identity(worker_id):
    with pytest.raises(ValueError, match="worker identity"):
        create_gazette_job_worker(
            repository=FakeRepository(),
            stage_effect_ledger=FakeLedger(),
            route_api_client=FakeClient(),
            worker_id=worker_id,
        )


@pytest.mark.parametrize("lease_seconds", [5, 29, 3601, True])
def test_composition_rejects_unsafe_lease(lease_seconds):
    with pytest.raises(ValueError, match="Worker lease"):
        create_gazette_job_worker(
            repository=FakeRepository(),
            stage_effect_ledger=FakeLedger(),
            route_api_client=FakeClient(),
            worker_id="worker-a",
            lease_seconds=lease_seconds,
        )
