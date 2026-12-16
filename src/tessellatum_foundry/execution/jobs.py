"""PostgreSQL-backed durable orchestration Job repository (psycopg 3)."""
from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from typing import Any


class JobStateError(RuntimeError):
    """Invalid Job lifecycle or lease operation."""


_TERMINAL = {"succeeded", "failed", "cancelled"}
_ALLOWED = {
    "queued": {"running", "cancelled"},
    "running": {"running", "queued", "waiting_for_review", "succeeded", "failed", "cancelled"},
    "waiting_for_review": {"queued", "cancelled"},
}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class PostgresJobRepository:
    """Transactional repository. connection_factory must return psycopg dict-row connections."""

    def __init__(self, connection_factory: Callable[[], Any]) -> None:
        self._connect = connection_factory

    def create(
        self,
        *,
        tenant_id: str,
        project_id: str,
        operation: str,
        idempotency_key: str,
        request: dict[str, Any],
        job_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        if not all(
            isinstance(value, str) and value.strip()
            for value in (tenant_id, project_id, operation, idempotency_key)
        ):
            raise ValueError("Tenant, project, operation and idempotency key are required.")
        if not isinstance(request, dict):
            raise ValueError("Job request must be an object.")
        payload = _canonical_json(request)
        checksum = hashlib.sha256(payload.encode()).hexdigest()
        identifier = job_id or "job:" + uuid.uuid4().hex
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO foundry_jobs
                (job_id,tenant_id,project_id,operation,status,idempotency_key,request_checksum,request)
                VALUES (%s,%s,%s,%s,'queued',%s,%s,%s::jsonb)
                ON CONFLICT (tenant_id,project_id,operation,idempotency_key)
                DO NOTHING RETURNING *""",
                (identifier, tenant_id, project_id, operation, idempotency_key, checksum, payload),
            )
            row = cur.fetchone()
            created = row is not None
            if created:
                cur.execute(
                    """INSERT INTO foundry_job_events(job_id,event_type,detail)
                    VALUES (%s,'job_queued',jsonb_build_object('operation',%s::text))""",
                    (identifier, operation),
                )
            else:
                cur.execute(
                    """SELECT * FROM foundry_jobs WHERE tenant_id=%s AND project_id=%s
                    AND operation=%s AND idempotency_key=%s FOR UPDATE""",
                    (tenant_id, project_id, operation, idempotency_key),
                )
                row = cur.fetchone()
                if row["request_checksum"].strip() != checksum:
                    raise JobStateError(
                        "Idempotency key was already used with a different request."
                    )
            return self._row(row), created

    def create_authenticated(
        self,
        *,
        tenant_id: str,
        project_id: str,
        operation: str,
        idempotency_key: str,
        request: dict[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        """Create a Job only when supplied scope matches session_user identity."""
        if not isinstance(operation, str) or not operation.strip():
            raise ValueError("Job operation is required.")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 255:
            raise ValueError("A 1–255 character idempotency key is required.")
        if not isinstance(request, dict):
            raise ValueError("Job request must be an object.")
        payload = _canonical_json(request)
        checksum = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT foundry_create_application_job(%s,%s,%s,%s,%s,%s::jsonb) AS result",
                (tenant_id, project_id, operation, idempotency_key, checksum, payload),
            )
            row = cur.fetchone()
            if row is None:
                raise JobStateError("Authenticated Job creation returned no result.")
            result = row["result"]
            if isinstance(result, str):
                result = json.loads(result)
            if not isinstance(result, dict) or not isinstance(result.get("job"), dict):
                raise JobStateError("Authenticated Job creation returned an invalid result.")
            return result["job"], bool(result.get("created"))

    def claim(
        self, *, worker_id: str, lease_seconds: int = 60,
        operation: str | None = None,
    ) -> dict[str, Any] | None:
        if not worker_id or not 5 <= lease_seconds <= 3600:
            raise ValueError("Worker ID and lease between 5 and 3600 seconds are required.")
        if operation is not None and (
            not isinstance(operation, str) or not operation.strip()
        ):
            raise ValueError("A non-empty Job operation is required when operation-scoped claiming is used.")
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT * FROM foundry_jobs
                WHERE status='queued' AND (%s::text IS NULL OR operation=%s)
                ORDER BY created_at,job_id LIMIT 1 FOR UPDATE SKIP LOCKED""",
                (operation, operation),
            )
            row = cur.fetchone()
            if row is None:
                return None
            cur.execute(
                """UPDATE foundry_jobs SET status='running',worker_id=%s,
                lease_expires_at=now()+(%s * interval '1 second'),heartbeat_at=now(),
                started_at=COALESCE(started_at,now()),updated_at=now()
                WHERE job_id=%s RETURNING *""",
                (worker_id, lease_seconds, row["job_id"]),
            )
            claimed = cur.fetchone()
            cur.execute(
                """INSERT INTO foundry_job_events(job_id,event_type,worker_id,detail)
                VALUES (%s,'job_claimed',%s,jsonb_build_object('lease_seconds',%s))""",
                (row["job_id"], worker_id, lease_seconds),
            )
            return self._row(claimed)

    def claim_authenticated(self, *, lease_seconds: int = 60) -> dict[str, Any] | None:
        """Claim through the database capability bound to session_user.

        Unlike claim(), this method supplies no worker, tenant, project, or
        operation identity. PostgreSQL derives all of them from the login map.
        """
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("Lease must be between 5 and 3600 seconds.")
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM foundry_claim_gazette_job(%s)",
                (lease_seconds,),
            )
            row = cur.fetchone()
            return self._row(row) if row is not None else None

    def heartbeat_authenticated(
        self, *, job_id: str, lease_seconds: int = 60
    ) -> dict[str, Any]:
        """Extend a lease through PostgreSQL's session_user-bound worker capability."""
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("Job ID is required.")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("Lease must be between 5 and 3600 seconds.")
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM foundry_heartbeat_gazette_job(%s, %s)",
                (job_id, lease_seconds),
            )
            row = cur.fetchone()
            if row is None:
                raise JobStateError("Authenticated heartbeat returned no Job.")
            return self._row(row)

    def transition_authenticated(
        self, *, job_id: str, new_status: str, event_type: str,
        stage: str | None = None, checkpoint: dict[str, Any] | None = None,
        run_ids: list[str] | None = None,
        artifact_refs: list[dict[str, Any]] | None = None,
        error: dict[str, Any] | None = None,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Advance a live claim using identity derived by PostgreSQL."""
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("Job ID is required.")
        if new_status not in {"running", "queued", "waiting_for_review", "succeeded", "failed", "cancelled"}:
            raise ValueError("Unsupported worker Job status.")
        if not isinstance(event_type, str) or not event_type.strip():
            raise ValueError("A Job event type is required.")
        for value, label in ((checkpoint, "checkpoint"), (detail, "detail"), (error, "error")):
            if value is not None and not isinstance(value, dict):
                raise ValueError(f"{label} must be a JSON object.")
        if run_ids is not None and not isinstance(run_ids, list):
            raise ValueError("run_ids must be a list.")
        if artifact_refs is not None and not isinstance(artifact_refs, list):
            raise ValueError("artifact_refs must be a list.")
        values = (
            job_id, new_status, event_type, stage,
            _canonical_json(checkpoint) if checkpoint is not None else None,
            _canonical_json(run_ids) if run_ids is not None else None,
            _canonical_json(artifact_refs) if artifact_refs is not None else None,
            _canonical_json(error) if error is not None else None,
            _canonical_json(detail or {}),
        )
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT * FROM foundry_transition_gazette_job(
                    %s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb
                )""",
                values,
            )
            row = cur.fetchone()
            if row is None:
                raise JobStateError("Authenticated transition returned no Job.")
            return self._row(row)

    def heartbeat(
        self,
        *,
        tenant_id: str,
        project_id: str,
        job_id: str,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> dict[str, Any]:
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("Lease must be between 5 and 3600 seconds.")
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """UPDATE foundry_jobs SET heartbeat_at=now(),
                lease_expires_at=now()+(%s * interval '1 second'),updated_at=now()
                WHERE job_id=%s AND tenant_id=%s AND project_id=%s AND status='running'
                AND worker_id=%s AND lease_expires_at>clock_timestamp() RETURNING *""",
                (lease_seconds, job_id, tenant_id, project_id, worker_id),
            )
            row = cur.fetchone()
            if row is None:
                raise JobStateError("Job lease is absent, expired, or owned by another worker.")
            return self._row(row)

    def transition(
        self,
        *,
        tenant_id: str,
        project_id: str,
        job_id: str,
        expected_status: str,
        new_status: str,
        event_type: str,
        worker_id: str | None = None,
        stage: str | None = None,
        checkpoint: dict[str, Any] | None = None,
        run_ids: list[str] | None = None,
        artifact_refs: list[dict[str, Any]] | None = None,
        error: dict[str, Any] | None = None,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT *, (lease_expires_at > clock_timestamp()) AS lease_valid
                FROM foundry_jobs WHERE job_id=%s AND tenant_id=%s
                AND project_id=%s FOR UPDATE""",
                (job_id, tenant_id, project_id),
            )
            current = cur.fetchone()
            if current is None:
                raise FileNotFoundError(f"Job {job_id} was not found.")
            if current["status"] in _TERMINAL:
                raise JobStateError("Terminal Jobs are immutable.")
            if new_status not in _ALLOWED.get(expected_status, set()):
                raise JobStateError(f"Invalid Job transition: {expected_status} -> {new_status}.")
            if current["status"] != expected_status:
                raise JobStateError("Job status changed; reload before transitioning.")
            if expected_status == "running":
                if not worker_id or current["worker_id"] != worker_id:
                    raise JobStateError("Only the lease-owning worker may transition this Job.")
                if not current["lease_valid"]:
                    raise JobStateError("Job lease has expired.")
            release_lease = new_status in _TERMINAL or new_status in {"queued", "waiting_for_review"}
            terminal = new_status in _TERMINAL
            cur.execute(
                """UPDATE foundry_jobs SET status=%s,stage=COALESCE(%s,stage),
                checkpoint=COALESCE(%s::jsonb,checkpoint),run_ids=COALESCE(%s::jsonb,run_ids),
                artifact_refs=COALESCE(%s::jsonb,artifact_refs),error=%s::jsonb,
                worker_id=CASE WHEN %s THEN NULL ELSE worker_id END,
                lease_expires_at=CASE WHEN %s THEN NULL ELSE lease_expires_at END,
                heartbeat_at=CASE WHEN %s THEN NULL ELSE heartbeat_at END,
                finished_at=CASE WHEN %s THEN now() ELSE NULL END,updated_at=now()
                WHERE job_id=%s RETURNING *""",
                (
                    new_status,
                    stage,
                    _canonical_json(checkpoint) if checkpoint is not None else None,
                    _canonical_json(run_ids) if run_ids is not None else None,
                    _canonical_json(artifact_refs) if artifact_refs is not None else None,
                    _canonical_json(error) if error is not None else None,
                    release_lease,
                    release_lease,
                    release_lease,
                    terminal,
                    job_id,
                ),
            )
            updated = cur.fetchone()
            cur.execute(
                """INSERT INTO foundry_job_events(job_id,event_type,stage,worker_id,detail)
                VALUES (%s,%s,%s,%s,%s::jsonb)""",
                (job_id, event_type, stage, worker_id, _canonical_json(detail or {})),
            )
            return self._row(updated)

    def resume_after_gazette_review(
        self,
        *,
        tenant_id: str,
        project_id: str,
        job_id: str,
        queue_artifact: dict[str, str],
        decision_artifact: dict[str, str],
        reviewer_subject: str,
    ) -> dict[str, Any]:
        """Atomically bind a trusted analyst decision to the paused queue and requeue."""
        required = ("artifact_id", "version", "checksum")
        for label, reference in (
            ("queue_artifact", queue_artifact),
            ("decision_artifact", decision_artifact),
        ):
            if not isinstance(reference, dict) or any(
                not isinstance(reference.get(key), str) or not reference[key].strip()
                for key in required
            ):
                raise ValueError(f"{label} requires artifact_id, version and checksum.")
        if not isinstance(reviewer_subject, str) or not reviewer_subject.strip():
            raise ValueError("A trusted reviewer subject is required.")

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT * FROM foundry_jobs WHERE job_id=%s AND tenant_id=%s
                AND project_id=%s FOR UPDATE""",
                (job_id, tenant_id, project_id),
            )
            current = cur.fetchone()
            if current is None:
                raise FileNotFoundError(f"Job {job_id} was not found.")
            if current["status"] != "waiting_for_review":
                raise JobStateError("Only a Job waiting for review can be resumed.")
            checkpoint = current["checkpoint"] or {}
            waiting_stage = checkpoint.get("waiting_at_stage")
            stage_fields = {
                "road_review": ("road_review_queue", "road_review_decision", "place_review"),
                "place_review": ("place_review_queue", "place_review_decision", "reconstruction"),
            }
            if waiting_stage not in stage_fields:
                raise JobStateError("Job is not paused at a supported Gazette review gate.")
            queue_field, decision_field, next_stage = stage_fields[waiting_stage]
            expected_queue = checkpoint.get(queue_field)
            if not isinstance(expected_queue, dict) or any(
                expected_queue.get(key) != queue_artifact[key] for key in required
            ):
                raise JobStateError("Review decision does not reference the exact paused queue snapshot.")
            if checkpoint.get(decision_field) is not None:
                raise JobStateError("A decision Artifact is already bound to this review gate.")

            updated_checkpoint = {
                **checkpoint,
                decision_field: dict(decision_artifact),
                "next_stage": next_stage,
                "review_resume": {
                    "reviewer_subject": reviewer_subject,
                    "reviewed_queue_artifact": dict(queue_artifact),
                },
            }
            artifacts = list(current["artifact_refs"] or [])
            decision_ref = dict(decision_artifact)
            if decision_ref not in artifacts:
                artifacts.append(decision_ref)
            cur.execute(
                """UPDATE foundry_jobs SET status='queued',checkpoint=%s::jsonb,
                artifact_refs=%s::jsonb,worker_id=NULL,lease_expires_at=NULL,
                heartbeat_at=NULL,finished_at=NULL,updated_at=now()
                WHERE job_id=%s RETURNING *""",
                (_canonical_json(updated_checkpoint), _canonical_json(artifacts), job_id),
            )
            updated = cur.fetchone()
            cur.execute(
                """INSERT INTO foundry_job_events(job_id,event_type,stage,detail)
                VALUES (%s,'job_review_resumed',%s,%s::jsonb)""",
                (
                    job_id,
                    waiting_stage,
                    _canonical_json({
                        "reviewer_subject": reviewer_subject,
                        "queue_artifact": dict(queue_artifact),
                        "decision_artifact": decision_ref,
                        "next_stage": next_stage,
                    }),
                ),
            )
            return self._row(updated)

    def list_recent(self, *, tenant_id: str, project_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """List the newest Jobs visible to one trusted tenant/project scope."""
        if not all(isinstance(value, str) and value.strip() for value in (tenant_id, project_id)):
            raise ValueError("Tenant and project scope are required.")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise ValueError("Job list limit must be between 1 and 100.")
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM foundry_jobs WHERE tenant_id=%s AND project_id=%s ORDER BY updated_at DESC, job_id DESC LIMIT %s",
                (tenant_id, project_id, limit),
            )
            return [self._row(row) for row in cur.fetchall()]
    def get(self, *, tenant_id: str, project_id: str, job_id: str) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT * FROM foundry_jobs WHERE job_id=%s
                AND tenant_id=%s AND project_id=%s""",
                (job_id, tenant_id, project_id),
            )
            row = cur.fetchone()
            if row is None:
                raise FileNotFoundError(f"Job {job_id} was not found.")
            return self._row(row)

    def get_claimed_job(self, *, job_id: str, worker_id: str) -> dict[str, Any]:
        """Resolve only a currently leased Job owned by this worker.

        This is the receiver-side trust lookup: callers provide no tenant or
        project scope, and expired/reassigned claims are indistinguishable
        from unknown Jobs.
        """
        if (
            not isinstance(job_id, str) or not job_id.strip()
            or not isinstance(worker_id, str) or not worker_id.strip()
        ):
            raise ValueError("Job ID and worker ID are required.")
        with self._connect() as conn, conn.cursor() as cur:
            # The database function derives worker, tenant and project from
            # session_user. The supplied worker_id is never an authority claim.
            cur.execute(
                "SELECT * FROM foundry_get_claimed_gazette_job(%s)",
                (job_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise FileNotFoundError("No active Job claim was found for this worker.")
            return self._row(row)

    def recover_expired_leases(self, *, limit: int = 50) -> list[str]:
        """Requeue expired leases for at-least-once recovery; checkpoints remain intact."""
        if not 1 <= limit <= 500:
            raise ValueError("Recovery batch must be between 1 and 500.")
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT job_id,worker_id FROM foundry_jobs
                WHERE status='running' AND lease_expires_at<=clock_timestamp()
                ORDER BY lease_expires_at,job_id LIMIT %s FOR UPDATE SKIP LOCKED""",
                (limit,),
            )
            expired = cur.fetchall()
            recovered = []
            for row in expired:
                cur.execute(
                    """UPDATE foundry_jobs SET status='queued',worker_id=NULL,
                    lease_expires_at=NULL,heartbeat_at=NULL,attempt=attempt+1,updated_at=now()
                    WHERE job_id=%s RETURNING job_id""",
                    (row["job_id"],),
                )
                recovered_id = cur.fetchone()["job_id"]
                cur.execute(
                    """INSERT INTO foundry_job_events
                    (job_id,event_type,worker_id,detail)
                    VALUES (%s,'job_lease_expired_requeued',%s,
                    jsonb_build_object('at_least_once',true))""",
                    (recovered_id, row["worker_id"]),
                )
                recovered.append(recovered_id)
            return recovered

    def list_events(
        self, *, tenant_id: str, project_id: str, job_id: str
    ) -> list[dict[str, Any]]:
        """Return append-only event history only after owner-scoped Job authorization."""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT 1 FROM foundry_jobs
                WHERE job_id=%s AND tenant_id=%s AND project_id=%s""",
                (job_id, tenant_id, project_id),
            )
            if cur.fetchone() is None:
                raise FileNotFoundError(f"Job {job_id} was not found.")
            cur.execute(
                """SELECT event_id,occurred_at,event_type,stage,worker_id,detail
                FROM foundry_job_events WHERE job_id=%s ORDER BY event_id""",
                (job_id,),
            )
            return [
                {**dict(row), "occurred_at": row["occurred_at"].isoformat()}
                for row in cur.fetchall()
            ]

    @staticmethod
    def _row(row: Any) -> dict[str, Any]:
        result = dict(row)
        for key in ("request", "checkpoint", "error", "run_ids", "artifact_refs"):
            value = result.get(key)
            if isinstance(value, str):
                result[key] = json.loads(value)
        for key in (
            "created_at",
            "updated_at",
            "started_at",
            "finished_at",
            "lease_expires_at",
            "heartbeat_at",
        ):
            if result.get(key) is not None:
                result[key] = result[key].isoformat()
        if isinstance(result.get("request_checksum"), str):
            result["request_checksum"] = result["request_checksum"].strip()
        return result


class WorkerJobRepository:
    """Narrow worker capability facade; no create, review or maintenance methods."""

    def __init__(
        self, repository: PostgresJobRepository, *, worker_id: str,
        operation: str = "gazette.route.reconstruct",
    ) -> None:
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("Worker identity is required.")
        if not isinstance(operation, str) or not operation.strip():
            raise ValueError("Worker operation is required.")
        self._repository = repository
        self._worker_id = worker_id
        self._operation = operation

    def claim(self, *, worker_id: str, lease_seconds: int = 60) -> dict[str, Any] | None:
        self._require_worker(worker_id)
        authenticated_claim = getattr(self._repository, "claim_authenticated", None)
        if authenticated_claim is None:
            raise JobStateError(
                "Worker repository does not provide the database-authenticated claim capability."
            )
        return authenticated_claim(lease_seconds=lease_seconds)

    def heartbeat(
        self, *, tenant_id: str, project_id: str, job_id: str,
        worker_id: str, lease_seconds: int = 60,
    ) -> dict[str, Any]:
        self._require_worker(worker_id)
        authenticated_heartbeat = getattr(self._repository, "heartbeat_authenticated", None)
        if authenticated_heartbeat is None:
            raise JobStateError(
                "Worker repository does not provide the database-authenticated heartbeat capability."
            )
        return authenticated_heartbeat(job_id=job_id, lease_seconds=lease_seconds)

    def transition(self, **kwargs: Any) -> dict[str, Any]:
        self._require_worker(kwargs.get("worker_id"))
        if kwargs.get("expected_status") != "running":
            raise JobStateError("Worker transitions are permitted only from an active running claim.")
        authenticated_transition = getattr(self._repository, "transition_authenticated", None)
        if authenticated_transition is None:
            raise JobStateError(
                "Worker repository does not provide the database-authenticated transition capability."
            )
        return authenticated_transition(
            job_id=kwargs["job_id"],
            new_status=kwargs["new_status"],
            event_type=kwargs["event_type"],
            stage=kwargs.get("stage"),
            checkpoint=kwargs.get("checkpoint"),
            run_ids=kwargs.get("run_ids"),
            artifact_refs=kwargs.get("artifact_refs"),
            error=kwargs.get("error"),
            detail=kwargs.get("detail"),
        )

    def get_claimed_job(self, *, job_id: str, worker_id: str) -> dict[str, Any]:
        self._require_worker(worker_id)
        return self._repository.get_claimed_job(
            job_id=job_id, worker_id=self._worker_id
        )

    def _require_worker(self, worker_id: Any) -> None:
        if worker_id != self._worker_id:
            raise JobStateError("Worker identity does not match this repository capability.")
