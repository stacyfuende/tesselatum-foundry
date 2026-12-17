"""Authenticated worker-to-gateway adapter for Gazette stage execution."""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

from tessellatum_foundry.execution.gazette_route_operation import (
    GazetteStageResult,
)


class WorkerGatewayStageError(RuntimeError):
    """The authenticated worker gateway did not complete a valid stage."""


class WorkerGatewayGazetteRouteStageDriver:
    """Send durable Gazette stages to the isolated worker gateway.

    The supplied HTTP client must carry a worker credential registered with
    the gateway's trusted WorkerPrincipalResolver. It is not a legacy GIS
    service token. The gateway independently verifies the live Job claim and
    derives tenant/project scope from PostgreSQL before invoking its handler.
    """

    def __init__(self, client: Any) -> None:
        if not callable(getattr(client, "post", None)):
            raise TypeError("Worker gateway client must implement post().")
        self.client = client

    def execute(
        self,
        *,
        stage: str,
        request: dict[str, Any],
        checkpoint: dict[str, Any],
        context: Any,
    ) -> GazetteStageResult:
        context.heartbeat()
        job = getattr(context, "job", None)
        job_id = job.get("job_id") if isinstance(job, dict) else None
        if not isinstance(job_id, str) or not job_id.strip():
            raise WorkerGatewayStageError("Trusted Job ID is missing from worker context.")
        if not isinstance(stage, str) or not stage.strip():
            raise WorkerGatewayStageError("Gazette stage is required.")
        if not isinstance(request, dict) or not isinstance(checkpoint, dict):
            raise WorkerGatewayStageError("Gazette request and checkpoint must be objects.")

        path = (
            "/v1/internal/jobs/"
            + quote(job_id, safe="")
            + "/stages/"
            + quote(stage, safe="")
        )
        response = self.client.post(
            path,
            {"request": request, "checkpoint": checkpoint},
        )
        if not isinstance(response, dict) or response.get("status") != "stage_completed":
            raise WorkerGatewayStageError("Authenticated worker gateway did not complete the stage.")
        result = response.get("result")
        if not isinstance(result, dict):
            raise WorkerGatewayStageError("Worker gateway returned an invalid stage result.")
        outcome = result.get("outcome")
        checkpoint_updates = result.get("checkpoint_updates")
        artifact_refs = result.get("artifact_refs", [])
        run_ids = result.get("run_ids", [])
        detail = result.get("detail", {})
        if outcome not in {"continue", "waiting_for_review", "succeeded"}:
            raise WorkerGatewayStageError("Worker gateway returned an unsupported stage outcome.")
        if not isinstance(checkpoint_updates, dict) or not isinstance(detail, dict):
            raise WorkerGatewayStageError("Worker gateway checkpoint or detail is invalid.")
        if not isinstance(artifact_refs, list) or any(not isinstance(item, dict) for item in artifact_refs):
            raise WorkerGatewayStageError("Worker gateway Artifact references are invalid.")
        if not isinstance(run_ids, list) or any(not isinstance(item, str) or not item for item in run_ids):
            raise WorkerGatewayStageError("Worker gateway Run references are invalid.")
        return GazetteStageResult(
            outcome=outcome,
            checkpoint_updates=checkpoint_updates,
            artifact_refs=tuple(artifact_refs),
            run_ids=tuple(run_ids),
            detail=detail,
        )
