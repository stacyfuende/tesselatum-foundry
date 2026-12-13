"""Trusted machine identity and active-Job authorization for internal workers."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from tessellatum_foundry.api.identity import (
    AuthenticationError,
    AuthorizationError,
    bearer_token_from_header,
)
from tessellatum_foundry.storage.artifact_catalog import (
    PostgresArtifactCatalog,
    TenantScopedArtifactStore,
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
_UNTRUSTED_SCOPE_FIELDS = frozenset({"tenant_id", "project_id", "worker_id"})


@dataclass(frozen=True, slots=True)
class AuthenticatedWorker:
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
    def resolve(self, bearer_token: str) -> AuthenticatedWorker | None: ...


class ClaimedJobRepository(Protocol):
    def get_claimed_job(self, *, job_id: str, worker_id: str) -> dict: ...


@dataclass(frozen=True, slots=True)
class WorkerJobScope:
    tenant_id: str
    project_id: str
    job_id: str
    worker_id: str
    operation: str
    stage: str
    idempotency_key: str


@dataclass(frozen=True, slots=True)
class AuthorizedWorkerStage:
    scope: WorkerJobScope
    artifacts: TenantScopedArtifactStore


def resolve_worker(
    resolver: WorkerPrincipalResolver, authorization: str | None
) -> AuthenticatedWorker:
    token = bearer_token_from_header(authorization)
    worker = resolver.resolve(token)
    if worker is None or not isinstance(worker, AuthenticatedWorker):
        raise AuthenticationError(
            "The worker credential is invalid, expired, or unregistered."
        )
    return worker


def _reject_untrusted_scope(value: Any) -> None:
    """Reject caller-supplied scope claims at every nesting level."""
    if isinstance(value, Mapping):
        if _UNTRUSTED_SCOPE_FIELDS.intersection(value):
            raise AuthorizationError(
                "Tenant, project and worker scope are derived from trusted records."
            )
        for nested in value.values():
            _reject_untrusted_scope(nested)
    elif isinstance(value, list):
        for nested in value:
            _reject_untrusted_scope(nested)


def authorize_gazette_stage(
    *,
    resolver: WorkerPrincipalResolver,
    repository: ClaimedJobRepository,
    authorization: str | None,
    job_id: str,
    operation: str,
    stage: str,
) -> WorkerJobScope:
    """Authorize a stage against a live claim and derive scope from its row."""
    if not isinstance(job_id, str) or not job_id.strip():
        raise AuthorizationError("A Job ID is required.")
    worker = resolve_worker(resolver, authorization)
    if operation != "gazette.route.reconstruct" or operation not in worker.operations:
        raise AuthorizationError("Worker is not registered for this operation.")
    if stage not in _GAZETTE_STAGES:
        raise AuthorizationError("Requested Gazette stage is not recognized.")

    job = repository.get_claimed_job(job_id=job_id, worker_id=worker.worker_id)
    if not isinstance(job, dict):
        raise AuthorizationError("Claimed Job repository returned an invalid record.")
    if (
        job.get("job_id") != job_id
        or job.get("worker_id") != worker.worker_id
        or job.get("status") != "running"
    ):
        raise AuthorizationError("The returned Job is not actively claimed by this worker.")
    if job.get("operation") != operation:
        raise AuthorizationError("Claimed Job operation does not match the request.")
    checkpoint = job.get("checkpoint") or {}
    if not isinstance(checkpoint, dict):
        raise AuthorizationError("Claimed Job checkpoint is invalid.")
    if checkpoint.get("next_stage", _GAZETTE_STAGES[0]) != stage:
        raise AuthorizationError(
            "Requested stage does not match the durable Job checkpoint."
        )
    tenant_id, project_id = job.get("tenant_id"), job.get("project_id")
    if not all(
        isinstance(value, str) and value.strip()
        for value in (tenant_id, project_id)
    ):
        raise AuthorizationError(
            "Claimed Job has no authoritative tenant/project scope."
        )
    return WorkerJobScope(
        tenant_id=tenant_id,
        project_id=project_id,
        job_id=job_id,
        worker_id=worker.worker_id,
        operation=operation,
        stage=stage,
        idempotency_key=f"{job_id}:{stage}",
    )


class WorkerStageAuthorizer:
    """Compose credential, live-claim and tenant-bound Artifact authorization."""

    def __init__(
        self,
        *,
        resolver: WorkerPrincipalResolver,
        repository: ClaimedJobRepository,
        artifact_catalog: PostgresArtifactCatalog,
    ) -> None:
        if not callable(getattr(repository, "get_claimed_job", None)):
            raise TypeError("A claimed Job repository is required.")
        if not all(
            callable(getattr(artifact_catalog, name, None))
            for name in ("put", "get", "read_bytes", "_scope")
        ):
            raise TypeError("A PostgreSQL Artifact catalog is required.")
        self._resolver = resolver
        self._repository = repository
        self._catalog = artifact_catalog

    def authorize(
        self,
        *,
        authorization: str | None,
        job_id: str,
        operation: str,
        stage: str,
        request_payload: dict[str, Any],
    ) -> AuthorizedWorkerStage:
        if not isinstance(request_payload, dict):
            raise TypeError("Worker stage request must be an object.")
        _reject_untrusted_scope(request_payload)
        scope = authorize_gazette_stage(
            resolver=self._resolver,
            repository=self._repository,
            authorization=authorization,
            job_id=job_id,
            operation=operation,
            stage=stage,
        )
        store = TenantScopedArtifactStore(
            self._catalog,
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
        )
        return AuthorizedWorkerStage(scope=scope, artifacts=store)
