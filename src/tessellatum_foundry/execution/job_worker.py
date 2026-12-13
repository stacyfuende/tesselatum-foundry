"""Lease-aware, checkpointed execution of durable orchestration Jobs.

Operation handlers own domain-specific stages. Each call to advance must be
restart-safe: external effects are at-least-once and should use stable request
fingerprints or inspect persisted immutable Artifacts before repeating work.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


class JobOperationError(RuntimeError):
    """A Job operation cannot advance safely."""


@dataclass(frozen=True, slots=True)
class JobStep:
    """One bounded orchestration step and its complete next checkpoint."""

    stage: str
    outcome: Literal["continue", "waiting_for_review", "succeeded"]
    checkpoint: dict[str, Any]
    run_ids: tuple[str, ...] = ()
    artifact_refs: tuple[dict[str, Any], ...] = ()
    detail: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.stage, str) or not self.stage.strip():
            raise ValueError("Job step stage must be a non-empty string.")
        if self.outcome not in {"continue", "waiting_for_review", "succeeded"}:
            raise ValueError("Unsupported Job step outcome.")
        if not isinstance(self.checkpoint, dict) or not isinstance(self.detail, dict):
            raise ValueError("Job checkpoint and event detail must be objects.")
        if any(not isinstance(item, str) or not item for item in self.run_ids):
            raise ValueError("Run references must be non-empty strings.")
        if any(not isinstance(item, dict) for item in self.artifact_refs):
            raise ValueError("Artifact references must be objects.")
        # Reject unserializable or non-finite values before attempting a DB write.
        json.dumps(
            {
                "checkpoint": self.checkpoint,
                "detail": self.detail,
                "artifact_refs": self.artifact_refs,
            },
            allow_nan=False,
        )


class JobOperation(Protocol):
    def advance(
        self,
        job: dict[str, Any],
        checkpoint: dict[str, Any],
        context: JobExecutionContext,
    ) -> JobStep:
        """Perform one bounded, restart-safe stage and return its next checkpoint."""
        ...


class JobRepository(Protocol):
    def claim(self, *, worker_id: str, lease_seconds: int = 60) -> dict[str, Any] | None: ...
    def heartbeat(
        self, *, tenant_id: str, project_id: str, job_id: str,
        worker_id: str, lease_seconds: int = 60,
    ) -> dict[str, Any]: ...
    def transition(self, **kwargs: Any) -> dict[str, Any]: ...


class JobOperationRegistry:
    """Explicit allowlist of executable Job operation handlers."""

    def __init__(self) -> None:
        self._operations: dict[str, JobOperation] = {}

    def register(self, operation: str, handler: JobOperation) -> None:
        if not isinstance(operation, str) or not operation.strip():
            raise ValueError("Operation name must be a non-empty string.")
        if operation in self._operations:
            raise ValueError(f"Job operation {operation!r} is already registered.")
        if not callable(getattr(handler, "advance", None)):
            raise TypeError("Job operation handler must implement advance().")
        self._operations[operation] = handler

    def require(self, operation: str) -> JobOperation:
        try:
            return self._operations[operation]
        except KeyError as error:
            raise JobOperationError(
                f"No worker handler is registered for operation {operation!r}."
            ) from error


class JobExecutionContext:
    """Lease heartbeat capability passed to a long-running operation stage."""

    def __init__(
        self, repository: JobRepository, job: dict[str, Any],
        worker_id: str, lease_seconds: int,
    ) -> None:
        self._repository = repository
        self._job = job
        self.worker_id = worker_id
        self.lease_seconds = lease_seconds


    @property
    def job(self) -> dict[str, Any]:
        """Read-only-by-convention snapshot used to derive trusted effect scope."""
        return dict(self._job)

    def heartbeat(self) -> dict[str, Any]:
        """Extend this Job's lease; raises if ownership or lease has been lost."""
        self._job = self._repository.heartbeat(
            tenant_id=self._job["tenant_id"],
            project_id=self._job["project_id"],
            job_id=self._job["job_id"],
            worker_id=self.worker_id,
            lease_seconds=self.lease_seconds,
        )
        return self._job


class JobWorker:
    """Claim Jobs and execute bounded stages with durable checkpoint transitions."""

    def __init__(
        self,
        *,
        repository: JobRepository,
        operations: JobOperationRegistry,
        worker_id: str,
        lease_seconds: int = 60,
        max_steps_per_claim: int = 8,
    ) -> None:
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("Worker ID is required.")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("Lease must be between 5 and 3600 seconds.")
        if not 1 <= max_steps_per_claim <= 100:
            raise ValueError("max_steps_per_claim must be between 1 and 100.")
        self.repository = repository
        self.operations = operations
        self.worker_id = worker_id
        self.lease_seconds = lease_seconds
        self.max_steps_per_claim = max_steps_per_claim

    def run_once(self) -> dict[str, Any] | None:
        """Claim and advance one Job; return None when the queue is empty."""
        job = self.repository.claim(
            worker_id=self.worker_id, lease_seconds=self.lease_seconds
        )
        if job is None:
            return None
        context = JobExecutionContext(
            self.repository, job, self.worker_id, self.lease_seconds
        )
        for step_number in range(self.max_steps_per_claim):
            try:
                handler = self.operations.require(job["operation"])
            except Exception as error:
                return self._fail(job, error)

            # Lease loss and database errors must escape. They are not operation
            # failures and must be recovered through the lease protocol.
            context.heartbeat()
            try:
                checkpoint = job.get("checkpoint") or {}
                step = handler.advance(job, checkpoint, context)
                if not isinstance(step, JobStep):
                    raise JobOperationError("Operation handler returned an invalid JobStep.")
            except Exception as error:
                return self._fail(job, error)

            run_ids = list(dict.fromkeys([*(job.get("run_ids") or []), *step.run_ids]))
            artifact_refs = _merge_artifact_refs(
                job.get("artifact_refs") or [], step.artifact_refs
            )
            if step.outcome == "continue" and step_number + 1 == self.max_steps_per_claim:
                new_status = "queued"
                event_type = "job_yielded"
            elif step.outcome == "continue":
                new_status = "running"
                event_type = "job_stage_completed"
            elif step.outcome == "waiting_for_review":
                new_status = "waiting_for_review"
                event_type = "job_waiting_for_review"
            else:
                new_status = "succeeded"
                event_type = "job_succeeded"

            # A failed checkpoint write is not a failed operation: let the
            # lease expire and replay from the last committed checkpoint.
            job = self.repository.transition(
                tenant_id=job["tenant_id"],
                project_id=job["project_id"],
                job_id=job["job_id"],
                expected_status="running",
                new_status=new_status,
                event_type=event_type,
                worker_id=self.worker_id,
                stage=step.stage,
                checkpoint=step.checkpoint,
                run_ids=run_ids,
                artifact_refs=artifact_refs,
                detail=step.detail,
            )
            if new_status != "running":
                return job
        return job

    def _fail(self, job: dict[str, Any], error: Exception) -> dict[str, Any]:
        """Record a safe operation failure without masking repository errors."""
        return self.repository.transition(
            tenant_id=job["tenant_id"],
            project_id=job["project_id"],
            job_id=job["job_id"],
            expected_status="running",
            new_status="failed",
            event_type="job_failed",
            worker_id=self.worker_id,
            stage=job.get("stage") or "dispatch",
            error={
                "code": "operation_failed",
                "exception_type": type(error).__name__,
            },
            detail={"reason": "The operation stage failed; inspect trusted worker logs."},
        )


def _merge_artifact_refs(
    existing: list[dict[str, Any]], additions: tuple[dict[str, Any], ...]
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in [*existing, *additions]:
        key = json.dumps(item, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if key not in seen:
            seen.add(key)
            merged.append(item)
    return merged
