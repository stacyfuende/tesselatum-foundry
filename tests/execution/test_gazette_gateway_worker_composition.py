from __future__ import annotations

from tessellatum_foundry.execution.gazette_route_operation import GazetteRouteOperation
from tessellatum_foundry.execution.gazette_worker import create_gazette_gateway_job_worker
from tessellatum_foundry.execution.gazette_worker_gateway import WorkerGatewayGazetteRouteStageDriver
from tessellatum_foundry.execution.idempotent_gazette_driver import IdempotentGazetteRouteStageDriver
from tessellatum_foundry.execution.job_worker import JobWorker


class FakeGatewayClient:
    def post(self, path, payload):
        return {}


def test_gateway_job_worker_uses_worker_gateway_driver_and_durable_effect_guard():
    worker = create_gazette_gateway_job_worker(
        repository=object(),
        stage_effect_ledger=object(),
        worker_gateway_client=FakeGatewayClient(),
        worker_id="gazette-worker-1",
    )

    assert isinstance(worker, JobWorker)
    operation = worker.operations.require("gazette.route.reconstruct")
    assert isinstance(operation, GazetteRouteOperation)
    assert isinstance(operation.driver, IdempotentGazetteRouteStageDriver)
    assert isinstance(operation.driver.driver, WorkerGatewayGazetteRouteStageDriver)
