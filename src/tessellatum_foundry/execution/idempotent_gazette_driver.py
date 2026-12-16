"""Receiver-independent idempotency guard for Gazette stage HTTP effects.

The ledger is deliberately owned by the trusted worker composition root. It
records intent before the HTTP call and caches the complete stage result. If a
worker dies after the remote API may have acted, lease expiry quarantines the
effect for reconciliation rather than repeating the request.
"""
from __future__ import annotations

from typing import Any

from tessellatum_foundry.execution.gazette_route_operation import (
    GazetteRouteStageDriver,
    GazetteStageResult,
)
from tessellatum_foundry.execution.stage_effects import PostgresStageEffectLedger


def _encode(result: GazetteStageResult) -> dict[str, Any]:
    return {
        "outcome": result.outcome,
        "checkpoint_updates": result.checkpoint_updates,
        "artifact_refs": list(result.artifact_refs),
        "run_ids": list(result.run_ids),
        "detail": result.detail or {},
    }


def _decode(value: dict[str, Any]) -> GazetteStageResult:
    if not isinstance(value, dict) or set(value) != {
        "outcome", "checkpoint_updates", "artifact_refs", "run_ids", "detail"
    }:
        raise ValueError("Cached Gazette stage result has an invalid shape.")
    return GazetteStageResult(
        outcome=value["outcome"],
        checkpoint_updates=value["checkpoint_updates"],
        artifact_refs=tuple(value["artifact_refs"]),
        run_ids=tuple(value["run_ids"]),
        detail=value["detail"],
    )


class _LeasedContext:
    """Renew both the Job lease and the stage-effect lease together."""

    def __init__(self, context: Any, ledger: PostgresStageEffectLedger,
                 effect_id: str, execution_token: str, lease_seconds: int) -> None:
        self._context = context
        self._ledger = ledger
        self._effect_id = effect_id
        self._execution_token = execution_token
        self._lease_seconds = lease_seconds
        self._job_id = context.job["job_id"]
        self._worker_id = context.worker_id

    @property
    def job(self) -> dict[str, Any]:
        """Forward the trusted Job snapshot to gateway-aware stage drivers."""
        return self._context.job

    def heartbeat(self) -> dict[str, Any]:
        job = self._context.heartbeat()
        self._ledger.heartbeat(
            effect_id=self._effect_id,
            execution_token=self._execution_token,
            job_id=self._job_id,
            worker_id=self._worker_id,
            lease_seconds=self._lease_seconds,
        )
        return job


class IdempotentGazetteRouteStageDriver:
    """Protect each worker-to-API stage call with a durable effect record.

    This prevents automatic duplicate HTTP calls after ambiguous worker
    failures. It does not make the remote API's internal provider effects
    exactly-once; an expired intent is quarantined for reconciliation.
    """

    def __init__(
        self,
        driver: GazetteRouteStageDriver,
        ledger: PostgresStageEffectLedger,
        *,
        lease_seconds: int = 300,
    ) -> None:
        if not callable(getattr(driver, "execute", None)):
            raise TypeError("Gazette route driver must implement execute().")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("Stage-effect lease must be between 5 and 3600 seconds.")
        self.driver = driver
        self.ledger = ledger
        self.lease_seconds = lease_seconds

    def execute(
        self, *, stage: str, request: dict[str, Any],
        checkpoint: dict[str, Any], context: Any,
    ) -> GazetteStageResult:
        job = getattr(context, "job", None)
        if not isinstance(job, dict):
            raise ValueError("Trusted Job context is required for stage-effect scope.")
        tenant_id, project_id, job_id = (
            job.get("tenant_id"), job.get("project_id"), job.get("job_id")
        )
        worker_id = getattr(context, "worker_id", None)
        if not all(isinstance(item, str) and item.strip()
                   for item in (tenant_id, project_id, job_id, worker_id)):
            raise ValueError("Trusted tenant, project and Job identifiers are required.")

        intent = self.ledger.begin(
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            worker_id=worker_id,
            operation="gazette.route.reconstruct",
            stage=stage,
            idempotency_key=f"{job_id}:{stage}",
            request={"request": request, "checkpoint": checkpoint},
            lease_seconds=self.lease_seconds,
        )
        if intent.get("replayed"):
            return _decode(intent.get("result"))

        effect_id = intent.get("effect_id")
        execution_token = intent.get("execution_token")
        if not all(isinstance(item, str) and item
                   for item in (effect_id, execution_token)):
            raise ValueError("Stage-effect ledger did not return execution ownership.")

        leased_context = _LeasedContext(
            context, self.ledger, effect_id, execution_token, self.lease_seconds
        )
        try:
            result = self.driver.execute(
                stage=stage, request=request, checkpoint=checkpoint,
                context=leased_context,
            )
            if not isinstance(result, GazetteStageResult):
                raise TypeError("Gazette route driver returned an invalid stage result.")
            self.ledger.complete(
                effect_id=effect_id,
                execution_token=execution_token,
                job_id=job_id,
                worker_id=worker_id,
                result=_encode(result),
            )
            return result
        except Exception:
            # The HTTP request may have reached the API even when the client
            # received no response. Never retry this intent automatically.
            self.ledger.require_reconciliation(
                effect_id=effect_id,
                execution_token=execution_token,
                job_id=job_id,
                worker_id=worker_id,
                reason="gazette_stage_http_outcome_uncertain",
            )
            raise
