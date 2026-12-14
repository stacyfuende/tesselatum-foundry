"""Trusted tenant-scoped Foundry composition for authenticated worker stages."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from tessellatum_foundry.api.worker_identity import WorkerJobScope
from tessellatum_foundry.execution.postgres_runs import PostgresRunRepository
from tessellatum_foundry.local import LocalFoundry
from tessellatum_foundry.storage.artifact_catalog import TenantScopedArtifactStore
from tessellatum_foundry.storage.postgres_definitions import PostgresDefinitionStore


_GAZETTE_STAGE_HANDLERS = frozenset({
    "route_candidate", "place_gazetteer_acquisition", "source_acquisition", "road_review", "place_review",
    "reconstruction", "validation", "report",
})


class WorkerRuntimeConfigurationError(ValueError):
    """The authenticated worker runtime cannot be safely composed."""


def create_tenant_scoped_foundry(
    *,
    scope: WorkerJobScope,
    connection_factory: Callable[[], Any],
    artifacts: TenantScopedArtifactStore,
    root: Path,
    worker: Any | None = None,
    reproject_worker: Any | None = None,
    network_route_worker: Any | None = None,
) -> LocalFoundry:
    """Compose all persistent Foundry stores from a live authenticated Job scope.

    The scope must come from WorkerStageAuthorizer after resolving the worker
    credential and verifying the active database Job claim. No tenant or project
    value is accepted from the stage request. All three stores are fixed to the
    same tenant/project before the LocalFoundry facade is created.
    """
    if not isinstance(scope, WorkerJobScope):
        raise WorkerRuntimeConfigurationError("An authenticated worker Job scope is required.")
    if not callable(connection_factory):
        raise WorkerRuntimeConfigurationError("A trusted PostgreSQL connection factory is required.")
    if not isinstance(artifacts, TenantScopedArtifactStore):
        raise WorkerRuntimeConfigurationError("A tenant-scoped ArtifactStore is required.")
    if (
        artifacts.tenant_id != scope.tenant_id
        or artifacts.project_id != scope.project_id
    ):
        raise WorkerRuntimeConfigurationError(
            "ArtifactStore scope does not match the authenticated Job scope."
        )
    if not isinstance(root, Path):
        raise WorkerRuntimeConfigurationError("A private worker runtime root Path is required.")

    runs = PostgresRunRepository(
        connection_factory,
        tenant_id=scope.tenant_id,
        project_id=scope.project_id,
    )
    definitions = PostgresDefinitionStore(
        connection_factory,
        tenant_id=scope.tenant_id,
        project_id=scope.project_id,
    )
    return LocalFoundry(
        root,
        worker=worker,
        reproject_worker=reproject_worker,
        network_route_worker=network_route_worker,
        artifact_store=artifacts,
        run_repository=runs,
        definition_store=definitions,
    )


def create_tenant_scoped_gazette_stage_executor(
    *,
    connection_factory: Callable[[], Any],
    runtime_root: Callable[[WorkerJobScope], Path],
    handlers: Mapping[str, Callable[..., dict[str, Any]]],
    worker: Any | None = None,
    reproject_worker: Any | None = None,
    network_route_worker: Any | None = None,
) -> Callable[..., dict[str, Any]]:
    """Bind explicit Gazette stage handlers to a fresh tenant-scoped Foundry.

    Handler names are an allowlist. Each handler receives the composed Foundry,
    authenticated scope, tenant-scoped ArtifactStore and validated request.
    """
    if not callable(connection_factory) or not callable(runtime_root):
        raise WorkerRuntimeConfigurationError(
            "Trusted connection and private runtime-root factories are required."
        )
    if not isinstance(handlers, Mapping) or not handlers:
        raise WorkerRuntimeConfigurationError("At least one explicit Gazette stage handler is required.")
    for stage, handler in handlers.items():
        if stage not in _GAZETTE_STAGE_HANDLERS or not callable(handler):
            raise WorkerRuntimeConfigurationError("Gazette stage handlers must be named callables.")

    def execute(*, scope: WorkerJobScope, artifacts: TenantScopedArtifactStore,
                payload: dict[str, Any]) -> dict[str, Any]:
        handler = handlers.get(scope.stage)
        if handler is None:
            raise WorkerRuntimeConfigurationError("No implementation is registered for this Gazette stage.")
        if (
            not isinstance(payload, dict)
            or set(payload) != {"request", "checkpoint"}
            or not isinstance(payload.get("request"), dict)
            or not isinstance(payload.get("checkpoint"), dict)
        ):
            raise WorkerRuntimeConfigurationError(
                "Gateway payload must contain request and checkpoint objects only."
            )
        request = payload["request"]
        checkpoint = payload["checkpoint"]
        foundry = create_tenant_scoped_foundry(
            scope=scope,
            connection_factory=connection_factory,
            artifacts=artifacts,
            root=runtime_root(scope),
            worker=worker,
            reproject_worker=reproject_worker,
            network_route_worker=network_route_worker,
        )
        result = handler(
            foundry=foundry,
            scope=scope,
            artifacts=artifacts,
            request=request,
            checkpoint=checkpoint,
        )
        if not isinstance(result, dict):
            raise TypeError("Gazette stage handler must return a JSON object.")
        return result

    return execute
