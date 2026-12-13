from __future__ import annotations

import pytest

from tessellatum_foundry.api.worker_identity import WorkerJobScope
from tessellatum_foundry.api.worker_runtime import (
    WorkerRuntimeConfigurationError,
    create_tenant_scoped_foundry,
    create_tenant_scoped_gazette_stage_executor,
)
from tessellatum_foundry.storage.artifact_catalog import TenantScopedArtifactStore


class FakeArtifactCatalog:
    def _scope(self, tenant_id: str, project_id: str) -> tuple[str, str]:
        if not tenant_id or not project_id:
            raise ValueError("scope required")
        return tenant_id, project_id

    def put(self, **kwargs):
        raise NotImplementedError

    def get(self, **kwargs):
        raise NotImplementedError

    def read_bytes(self, **kwargs):
        raise NotImplementedError


def _scope(stage: str = "route_candidate") -> WorkerJobScope:
    return WorkerJobScope(
        tenant_id="tenant-a",
        project_id="project-a",
        job_id="job-123",
        worker_id="worker-1",
        operation="gazette.route.reconstruct",
        stage=stage,
        idempotency_key=f"job-123:{stage}",
    )


def _artifacts(tenant_id: str = "tenant-a", project_id: str = "project-a"):
    return TenantScopedArtifactStore(
        FakeArtifactCatalog(), tenant_id=tenant_id, project_id=project_id
    )


def test_tenant_scoped_foundry_composes_all_persistent_stores_from_job_scope(tmp_path):
    artifacts = _artifacts()
    foundry = create_tenant_scoped_foundry(
        scope=_scope(),
        connection_factory=lambda: None,
        artifacts=artifacts,
        root=tmp_path / "worker-runtime",
    )

    assert foundry.artifacts is artifacts
    assert foundry.runs.tenant_id == "tenant-a"
    assert foundry.runs.project_id == "project-a"
    assert foundry.definitions.tenant_id == "tenant-a"
    assert foundry.definitions.project_id == "project-a"
    assert foundry.cell_runner.artifact_store is artifacts
    assert foundry.cell_runner.run_repository is foundry.runs
    assert foundry.recipes.definitions is foundry.definitions


def test_tenant_scoped_foundry_rejects_artifact_store_scope_mismatch(tmp_path):
    with pytest.raises(WorkerRuntimeConfigurationError, match="does not match"):
        create_tenant_scoped_foundry(
            scope=_scope(),
            connection_factory=lambda: None,
            artifacts=_artifacts("tenant-b", "project-a"),
            root=tmp_path / "worker-runtime",
        )


def test_gazette_stage_executor_dispatches_only_registered_stage_handlers(tmp_path):
    artifacts = _artifacts()
    received = {}

    def route_candidate_handler(*, foundry, scope, artifacts, request, checkpoint):
        received["scope"] = scope
        received["foundry"] = foundry
        received["artifacts"] = artifacts
        received["request"] = request
        received["checkpoint"] = checkpoint
        return {"candidate": "created"}

    executor = create_tenant_scoped_gazette_stage_executor(
        connection_factory=lambda: None,
        runtime_root=lambda scope: tmp_path / scope.job_id,
        handlers={"route_candidate": route_candidate_handler},
    )
    request = {"route_id": "GN16879-01"}
    checkpoint = {"next_stage": "route_candidate"}
    result = executor(
        scope=_scope(),
        artifacts=artifacts,
        payload={"request": request, "checkpoint": checkpoint},
    )

    assert result == {"candidate": "created"}
    assert received["scope"] == _scope()
    assert received["artifacts"] is artifacts
    assert received["request"] == request
    assert received["checkpoint"] == checkpoint
    assert received["foundry"].runs.tenant_id == "tenant-a"
    assert received["foundry"].definitions.project_id == "project-a"


def test_gazette_stage_executor_fails_closed_for_unregistered_stage(tmp_path):
    executor = create_tenant_scoped_gazette_stage_executor(
        connection_factory=lambda: None,
        runtime_root=lambda scope: tmp_path / scope.job_id,
        handlers={"route_candidate": lambda **kwargs: {}},
    )
    with pytest.raises(WorkerRuntimeConfigurationError, match="No implementation"):
        executor(scope=_scope("validation"), artifacts=_artifacts(), payload={})


def test_tenant_scoped_foundry_requires_a_path_root():
    with pytest.raises(WorkerRuntimeConfigurationError, match="root Path"):
        create_tenant_scoped_foundry(
            scope=_scope(),
            connection_factory=lambda: None,
            artifacts=_artifacts(),
            root="runtime",  # type: ignore[arg-type]
        )
