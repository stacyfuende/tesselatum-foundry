from __future__ import annotations

from tessellatum_foundry.execution.gazette_route_operation import GazetteStageResult
from tessellatum_foundry.execution.gazette_worker_gateway import (
    WorkerGatewayGazetteRouteStageDriver,
    WorkerGatewayStageError,
)


class FakeWorkerContext:
    def __init__(self, job):
        self.job = job
        self.worker_id = "worker-a"
        self.heartbeats = 0

    def heartbeat(self):
        self.heartbeats += 1
        return self.job


class FakeGatewayClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, path, payload):
        self.calls.append((path, payload))
        return self.response


def test_gateway_driver_sends_worker_credential_request_to_exact_job_stage():
    response = {
        "status": "stage_completed",
        "result": {
            "outcome": "continue",
            "checkpoint_updates": {"candidate_id": "candidate-1"},
            "artifact_refs": [{"artifact_id": "candidate", "version": "1.0.0"}],
            "run_ids": ["run-1"],
            "detail": {"source": "foundry"},
        },
    }
    client = FakeGatewayClient(response)
    context = FakeWorkerContext({"job_id": "job with space"})
    driver = WorkerGatewayGazetteRouteStageDriver(client)

    result = driver.execute(
        stage="route_candidate",
        request={"route_id": "GN16879-01"},
        checkpoint={"next_stage": "route_candidate"},
        context=context,
    )

    assert context.heartbeats == 1
    assert client.calls == [(
        "/v1/internal/jobs/job%20with%20space/stages/route_candidate",
        {
            "request": {"route_id": "GN16879-01"},
            "checkpoint": {"next_stage": "route_candidate"},
        },
    )]
    assert result == GazetteStageResult(
        outcome="continue",
        checkpoint_updates={"candidate_id": "candidate-1"},
        artifact_refs=({"artifact_id": "candidate", "version": "1.0.0"},),
        run_ids=("run-1",),
        detail={"source": "foundry"},
    )


def test_gateway_driver_requires_trusted_job_context():
    driver = WorkerGatewayGazetteRouteStageDriver(FakeGatewayClient({}))
    context = FakeWorkerContext({})

    try:
        driver.execute(
            stage="route_candidate",
            request={},
            checkpoint={},
            context=context,
        )
    except WorkerGatewayStageError as error:
        assert "Job ID" in str(error)
    else:
        raise AssertionError("Missing Job ID must fail closed.")


def test_gateway_driver_rejects_uncompleted_or_malformed_gateway_responses():
    for response in (
        {"status": "failed"},
        {"status": "stage_completed", "result": []},
        {"status": "stage_completed", "result": {"outcome": "approved"}},
        {"status": "stage_completed", "result": {
            "outcome": "continue", "checkpoint_updates": [], "detail": {},
        }},
    ):
        driver = WorkerGatewayGazetteRouteStageDriver(FakeGatewayClient(response))
        try:
            driver.execute(
                stage="route_candidate",
                request={},
                checkpoint={},
                context=FakeWorkerContext({"job_id": "job-1"}),
            )
        except WorkerGatewayStageError:
            pass
        else:
            raise AssertionError("Malformed gateway responses must fail closed.")


def test_idempotency_lease_wrapper_forwards_trusted_job_context_to_gateway_driver():
    from tessellatum_foundry.execution.idempotent_gazette_driver import (
        IdempotentGazetteRouteStageDriver,
    )

    class FakeLedger:
        def __init__(self):
            self.completed = None
            self.heartbeats = 0

        def begin(self, **kwargs):
            return {
                "replayed": False,
                "effect_id": "effect-1",
                "execution_token": "lease-1",
            }

        def heartbeat(self, **kwargs):
            self.heartbeats += 1

        def complete(self, **kwargs):
            self.completed = kwargs["result"]

        def require_reconciliation(self, **kwargs):
            raise AssertionError("Successful gateway response must not be quarantined.")

    gateway = FakeGatewayClient({
        "status": "stage_completed",
        "result": {
            "outcome": "continue",
            "checkpoint_updates": {"next": "source_acquisition"},
            "artifact_refs": [],
            "run_ids": [],
            "detail": {},
        },
    })
    ledger = FakeLedger()
    context = FakeWorkerContext({
        "job_id": "job-123",
        "tenant_id": "tenant-a",
        "project_id": "project-a",
    })
    guarded = IdempotentGazetteRouteStageDriver(
        WorkerGatewayGazetteRouteStageDriver(gateway),
        ledger,
    )

    result = guarded.execute(
        stage="route_candidate",
        request={"route_id": "GN16879-01"},
        checkpoint={"next_stage": "route_candidate"},
        context=context,
    )

    assert result.outcome == "continue"
    assert gateway.calls[0][0] == "/v1/internal/jobs/job-123/stages/route_candidate"
    assert context.heartbeats == 1
    assert ledger.heartbeats == 1
    assert ledger.completed is not None
