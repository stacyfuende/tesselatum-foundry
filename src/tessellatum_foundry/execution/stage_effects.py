"""Durable receiver-side idempotency for external workflow stage effects."""
from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from typing import Any


class StageEffectError(RuntimeError):
    """Base class for durable stage-effect errors."""


class StageEffectConflict(StageEffectError):
    """An idempotency key was reused with a different request."""


class StageEffectInProgress(StageEffectError):
    """Another live execution owns the idempotency key."""


class StageEffectReconciliationRequired(StageEffectError):
    """An earlier effect may have happened and requires reconciliation."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class PostgresStageEffectLedger:
    """PostgreSQL ledger. Connections must provide psycopg dict-row cursors."""

    def __init__(self, connection_factory: Callable[[], Any]) -> None:
        self._connect = connection_factory

    def begin(
        self, *, tenant_id: str, project_id: str, job_id: str, worker_id: str,
        operation: str, stage: str, idempotency_key: str,
        request: dict[str, Any], lease_seconds: int = 120,
    ) -> dict[str, Any]:
        scope = (tenant_id, project_id, operation, stage, idempotency_key)
        if not all(isinstance(v, str) and v.strip() for v in (*scope, job_id, worker_id)):
            raise ValueError("Tenant, project, Job, worker, operation, stage and idempotency key are required.")
        if not isinstance(request, dict):
            raise ValueError("Stage-effect request must be a JSON object.")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("Stage-effect lease must be between 5 and 3600 seconds.")
        payload = _canonical_json(request)
        checksum = hashlib.sha256(payload.encode()).hexdigest()
        effect_id = "effect:" + uuid.uuid4().hex
        execution_token = uuid.uuid4().hex

        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    """SELECT * FROM foundry_begin_gazette_stage_effect(
                        %s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s
                    )""",
                    (effect_id, execution_token, job_id, operation, stage,
                     idempotency_key, checksum, payload, lease_seconds),
                )
                row = cur.fetchone()
        except Exception as exc:
            code = getattr(exc, "sqlstate", None)
            message = str(exc).lower()
            if code == "23505":
                raise StageEffectConflict(
                    "Idempotency key was already used with a different Job or request."
                ) from exc
            if code == "55000" and "reconciliation" in message:
                raise StageEffectReconciliationRequired(
                    "Prior stage effect requires reconciliation before any retry."
                ) from exc
            if code == "55000" and "live execution" in message:
                raise StageEffectInProgress(
                    "A live execution already owns this stage effect."
                ) from exc
            if code == "55000":
                raise StageEffectError(
                    "A live Gazette Job claim owned by this worker is required."
                ) from exc
            raise

        if row is None:
            raise StageEffectError("Database stage-effect capability returned no record.")
        result = self._row(row)
        if result["status"] == "reconciliation_required":
            # The function returns this state so the quarantine update commits
            # before the application raises the retry-blocking exception.
            raise StageEffectReconciliationRequired(
                "Stage-effect lease expired; the prior provider effect must be reconciled."
            )
        if result["status"] == "succeeded":
            return self._row(row, replayed=True)
        return self._row(row, execution_token=execution_token, replayed=False)

    def heartbeat(
        self, *, effect_id: str, execution_token: str, job_id: str,
        worker_id: str, lease_seconds: int = 120,
        operation: str = "gazette.route.reconstruct",
    ) -> dict[str, Any]:
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("Stage-effect lease must be between 5 and 3600 seconds.")
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM foundry_heartbeat_gazette_stage_effect(%s,%s,%s,%s,%s)",
                    (effect_id, execution_token, job_id, operation, lease_seconds),
                )
                row = cur.fetchone()
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "55000":
                raise StageEffectError(
                    "Stage-effect heartbeat rejected: owner, Job claim or lease is invalid."
                ) from exc
            raise
        if row is None:
            raise StageEffectError("Stage-effect heartbeat returned no record.")
        return self._row(row)

    def complete(
        self, *, effect_id: str, execution_token: str, job_id: str,
        worker_id: str, result: dict[str, Any],
        operation: str = "gazette.route.reconstruct",
    ) -> dict[str, Any]:
        if not isinstance(result, dict):
            raise ValueError("Stage-effect result must be a JSON object.")
        payload = _canonical_json(result)
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM foundry_complete_gazette_stage_effect(%s,%s,%s,%s,%s::jsonb)",
                    (effect_id, execution_token, job_id, operation, payload),
                )
                row = cur.fetchone()
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "55000":
                raise StageEffectError(
                    "Stage effect cannot be completed: token, Job claim or lease is invalid."
                ) from exc
            raise
        if row is None:
            raise StageEffectError("Stage-effect completion returned no record.")
        return self._row(row)

    def require_reconciliation(
        self, *, effect_id: str, execution_token: str, job_id: str,
        worker_id: str, reason: str,
        operation: str = "gazette.route.reconstruct",
    ) -> dict[str, Any]:
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("A reconciliation reason is required.")
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM foundry_quarantine_gazette_stage_effect(%s,%s,%s,%s,%s)",
                    (effect_id, execution_token, job_id, operation, reason.strip()[:200]),
                )
                row = cur.fetchone()
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "55000":
                raise StageEffectError(
                    "Stage effect is not owned by this live execution."
                ) from exc
            raise
        if row is None:
            raise StageEffectError("Stage-effect quarantine returned no record.")
        return self._row(row)

    def resolve_reconciliation(
        self, *, tenant_id: str, project_id: str, effect_id: str,
        reconciler_id: str, evidence: dict[str, Any], result: dict[str, Any],
    ) -> dict[str, Any]:
        """Record a verified pre-existing provider result; never rerun the effect."""
        if not all(isinstance(value, str) and value.strip() for value in
                   (tenant_id, project_id, effect_id, reconciler_id)):
            raise ValueError("Tenant, project, effect and reconciler identifiers are required.")
        if not isinstance(evidence, dict) or not all(
            isinstance(evidence.get(key), str) and evidence[key].strip()
            for key in ("method", "reference")
        ):
            raise ValueError("Reconciliation evidence requires method and reference strings.")
        if not isinstance(result, dict):
            raise ValueError("Reconciled stage-effect result must be an object.")
        evidence_payload = _canonical_json(evidence)
        result_payload = _canonical_json(result)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """UPDATE foundry_stage_effects
                SET status='succeeded', result=%s::jsonb,
                    reconciliation_evidence=%s::jsonb, resolved_by=%s,
                    resolved_at=clock_timestamp(), reconciliation_reason=NULL,
                    completed_at=clock_timestamp(), updated_at=clock_timestamp()
                WHERE effect_id=%s AND tenant_id=%s AND project_id=%s
                  AND status='reconciliation_required'
                RETURNING *""",
                (result_payload, evidence_payload, reconciler_id,
                 effect_id, tenant_id, project_id),
            )
            row = cur.fetchone()
            if row is None:
                raise StageEffectError(
                    "Stage effect is not awaiting reconciliation in this tenant/project."
                )
            return self._row(row)

    def get(self, *, tenant_id: str, project_id: str, effect_id: str) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT * FROM foundry_stage_effects
                WHERE effect_id=%s AND tenant_id=%s AND project_id=%s""",
                (effect_id, tenant_id, project_id),
            )
            row = cur.fetchone()
            if row is None:
                raise FileNotFoundError(f"Stage effect {effect_id} was not found.")
            return self._row(row)

    @staticmethod
    def _row(row: Any, *, execution_token: str | None = None,
             replayed: bool | None = None) -> dict[str, Any]:
        result = dict(row)
        for key in ("request", "result", "reconciliation_evidence"):
            value = result.get(key)
            if isinstance(value, str):
                result[key] = json.loads(value)
        for key in ("created_at", "updated_at", "completed_at", "lease_expires_at", "resolved_at"):
            if result.get(key) is not None:
                result[key] = result[key].isoformat()
        result.pop("lease_valid", None)
        if execution_token is not None:
            result["execution_token"] = execution_token
        if replayed is not None:
            result["replayed"] = replayed
        return result


class WorkerStageEffectLedger:
    """Worker-only stage-effect capability; reconciliation resolution is excluded."""

    def __init__(
        self, ledger: PostgresStageEffectLedger, *, worker_id: str,
        operation: str = "gazette.route.reconstruct",
    ) -> None:
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("Worker identity is required.")
        if operation not in {
            "gazette.route.reconstruct",
            "gazette.route.reconstruct.gateway",
        }:
            raise ValueError("Worker operation is outside the Gazette stage-effect capabilities.")
        self._ledger = ledger
        self._worker_id = worker_id
        self._operation = operation
        self._stages = frozenset({
            "route_candidate", "source_acquisition", "road_review",
            "place_review", "reconstruction", "validation", "report",
        })

    def begin(self, **kwargs: Any) -> dict[str, Any]:
        self._require_worker(kwargs.get("worker_id"))
        if kwargs.get("operation") != self._operation or kwargs.get("stage") not in self._stages:
            raise StageEffectError("Operation or stage is outside this worker capability.")
        return self._ledger.begin(**kwargs)

    def heartbeat(self, **kwargs: Any) -> dict[str, Any]:
        self._require_worker(kwargs.get("worker_id"))
        kwargs["operation"] = self._operation
        return self._ledger.heartbeat(**kwargs)

    def complete(self, **kwargs: Any) -> dict[str, Any]:
        self._require_worker(kwargs.get("worker_id"))
        kwargs["operation"] = self._operation
        return self._ledger.complete(**kwargs)

    def require_reconciliation(self, **kwargs: Any) -> dict[str, Any]:
        self._require_worker(kwargs.get("worker_id"))
        kwargs["operation"] = self._operation
        return self._ledger.require_reconciliation(**kwargs)

    def _require_worker(self, worker_id: Any) -> None:
        if worker_id != self._worker_id:
            raise StageEffectError(
                "Worker identity does not match this stage-effect capability."
            )
