from __future__ import annotations

from tessellatum_foundry.execution.gazette_route_operation import GazetteStageResult
from tessellatum_foundry.execution.gazette_worker_gateway import (
    WorkerGatewayGazetteRouteStageDriver,
    WorkerGatewayStageError,
)


class FakeWorkerContext:
    def __init__(self, job):
        self.job = job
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
    context = FakeWorkerContext({"job_id": "job/with space"})
    driver = WorkerGatewayGazetteRouteStageDriver(client)

    result = driver.execute(
        stage="route_candidate",
        request={"route_id": "GN16879-01"},
        checkpoint={"next_stage": "route_candidate"},
        context=context,
    )

    assert context.heartbeats == 1
    assert client.calls == [(
        "/v1/internal/jobs/job%2Fwith%20space/stages/route_candidate",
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
