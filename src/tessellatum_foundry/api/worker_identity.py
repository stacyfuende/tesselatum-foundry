"""Trusted machine identity and active-Job authorization for internal workers.

A deployment adapter must validate the worker credential (issuer, audience,
expiry, revocation and worker registration). The API then resolves the Job's
tenant/project scope from PostgreSQL; callers never supply that scope.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from tessellatum_foundry.api.identity import (
    AuthenticationError,
    bearer_token_from_header,
    AuthorizationError,
)

_GAZETTE_STAGES = (
    "route_candidate",
    "source_acquisition",
    "road_review",
    "place_review",
    "reconstruction",
    "validation",
    "report",
)


@dataclass(frozen=True, slots=True)
class AuthenticatedWorker:
    """Machine identity established by a trusted deployment adapter."""

    issuer: str
    subject: str
    audience: str
    worker_id: str
    operations: frozenset[str]

    def __post_init__(self) -> None:
        for name in ("issuer", "subject", "audience", "worker_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Worker {name} must be a non-empty string.")
        if not isinstance(self.operations, frozenset) or not self.operations:
            raise ValueError("Worker operations must be a non-empty frozenset.")
        if any(not isinstance(item, str) or not item.strip() for item in self.operations):
            raise ValueError("Worker operations must contain non-empty strings.")


class WorkerPrincipalResolver(Protocol):
    """Validates a machine credential and resolves its registered identity."""

    def resolve(self, bearer_token: str) -> AuthenticatedWorker | None:
        ...


class ClaimedJobRepository(Protocol):
    """Narrow repository contract for resolving a live worker-owned Job."""

    def get_claimed_job(self, *, job_id: str, worker_id: str) -> dict:
        ...


@dataclass(frozen=True, slots=True)
class WorkerJobScope:
    """Authoritative scope and effect key derived from a live Job claim."""

    tenant_id: str
    project_id: str
    job_id: str
    worker_id: str
    operation: str
    stage: str
    idempotency_key: str


def resolve_worker(
    resolver: WorkerPrincipalResolver, authorization: str | None
) -> AuthenticatedWorker:
    """Resolve a verified machine principal; never accept a user principal here."""
    token = bearer_token_from_header(authorization)
    worker = resolver.resolve(token)
    if worker is None or not isinstance(worker, AuthenticatedWorker):
        raise AuthenticationError("The worker credential is invalid, expired, or unregistered.")
    return worker


def authorize_gazette_stage(
    *,
    resolver: WorkerPrincipalResolver,
    repository: ClaimedJobRepository,
    authorization: str | None,
    job_id: str,
    operation: str,
    stage: str,
) -> WorkerJobScope:
    """Authorize one stage against a live PostgreSQL claim and derive scope.

    The Job lookup checks status, worker ownership and lease validity in the
    database. Operation and next-stage checks prevent a valid worker credential
    from being reused to execute an unrelated Job or stage.
    """
    worker = resolve_worker(resolver, authorization)
    if operation != "gazette.route.reconstruct" or operation not in worker.operations:
        raise AuthorizationError("Worker is not registered for this operation.")
    if stage not in _GAZETTE_STAGES:
        raise AuthorizationError("Requested Gazette stage is not recognized.")
    job = repository.get_claimed_job(job_id=job_id, worker_id=worker.worker_id)
    if job.get("operation") != operation:
        raise AuthorizationError("Claimed Job operation does not match the request.")
    checkpoint = job.get("checkpoint") or {}
    if not isinstance(checkpoint, dict):
        raise AuthorizationError("Claimed Job checkpoint is invalid.")
    expected_stage = checkpoint.get("next_stage", _GAZETTE_STAGES[0])
    if expected_stage != stage:
        raise AuthorizationError("Requested stage does not match the durable Job checkpoint.")
    tenant_id, project_id = job.get("tenant_id"), job.get("project_id")
    if not all(isinstance(value, str) and value.strip() for value in (tenant_id, project_id)):
        raise AuthorizationError("Claimed Job has no authoritative tenant/project scope.")
    return WorkerJobScope(
        tenant_id=tenant_id,
        project_id=project_id,
        job_id=job_id,
        worker_id=worker.worker_id,
        operation=operation,
        stage=stage,
        idempotency_key=f"{job_id}:{stage}",
    )
