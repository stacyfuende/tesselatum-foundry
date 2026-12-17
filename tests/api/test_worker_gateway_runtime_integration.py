from __future__ import annotations

import json
import threading
from urllib.request import Request, urlopen

from tessellatum_foundry.api.worker_gateway import create_worker_gateway_server
from tessellatum_foundry.api.worker_identity import AuthenticatedWorker
from tessellatum_foundry.api.worker_runtime import create_tenant_scoped_gazette_stage_executor
from tessellatum_foundry.execution.gazette_worker_gateway import (
    WorkerGatewayGazetteRouteStageDriver,
)
from tessellatum_foundry.execution.stage_effects import StageEffectConflict, StageEffectInProgress, StageEffectReconciliationRequired



class StageEffectLedger:
    def __init__(self):
        self.effects = {}

    def begin(self, *, tenant_id, project_id, job_id, worker_id, operation, stage,
              idempotency_key, request, lease_seconds):
        key = (tenant_id, project_id, operation, stage, idempotency_key)
        existing = self.effects.get(key)
        if existing:
            if existing["request"] != request:
                raise StageEffectConflict("payload conflict")
            if existing["status"] == "succeeded":
                return {"replayed": True, "result": existing["result"]}
            if existing["status"] == "reconciliation_required":
                raise StageEffectReconciliationRequired("reconcile")
            raise StageEffectInProgress("in progress")
        effect = {"request": request, "status": "in_progress",
                  "effect_id": "effect-1", "execution_token": "token-1"}
        self.effects[key] = effect
        return {"replayed": False, "effect_id": effect["effect_id"],
                "execution_token": effect["execution_token"]}

    def complete(self, *, effect_id, execution_token, job_id, worker_id, operation, result):
        for effect in self.effects.values():
            if effect["effect_id"] == effect_id and effect["execution_token"] == execution_token:
                effect["status"], effect["result"] = "succeeded", result
                return effect
        raise RuntimeError("effect not owned")

    def require_reconciliation(self, *, effect_id, execution_token, job_id, worker_id, operation, reason):
        for effect in self.effects.values():
            if effect["effect_id"] == effect_id and effect["execution_token"] == execution_token:
                effect["status"] = "reconciliation_required"
                return effect
        raise RuntimeError("effect not owned")


class Resolver:
    def resolve(self, token):
        if token != "registered-worker-credential":
            return None
        return AuthenticatedWorker(
            issuer="https://workers.example.test/",
            subject="gazette-worker",
            audience="foundry-worker-api",
            worker_id="worker-01",
            operations=frozenset({"gazette.route.reconstruct"}),
        )


class JobRepository:
    def get_claimed_job(self, *, job_id, worker_id):
        if (job_id, worker_id) != ("job-123", "worker-01"):
            raise FileNotFoundError
        return {
            "job_id": job_id,
            "worker_id": worker_id,
            "tenant_id": "tenant-1",
            "project_id": "project-1",
            "operation": "gazette.route.reconstruct",
            "status": "running",
            "checkpoint": {"next_stage": "route_candidate"},
        }


class ArtifactCatalog:
    def _scope(self, tenant_id, project_id):
        return tenant_id, project_id

    def put(self, **kwargs):
        raise NotImplementedError

    def get(self, **kwargs):
        raise NotImplementedError

    def read_bytes(self, **kwargs):
        raise NotImplementedError


class WorkerContext:
    job = {"job_id": "job-123"}

    def heartbeat(self):
        return self.job


class GatewayHttpClient:
    def __init__(self, server):
        self.base_url = f"http://127.0.0.1:{server.server_port}"

    def post(self, path, payload):
        body = json.dumps(payload).encode()
        request = Request(
            self.base_url + path,
            data=body,
            method="POST",
            headers={
                "Authorization": "Bearer registered-worker-credential",
                "Content-Type": "application/json",
                "Content-Length": str(len(body)),
            },
        )
        with urlopen(request, timeout=3) as response:
            return json.loads(response.read())


def test_worker_gateway_composes_and_executes_stage_with_same_trusted_scope(tmp_path):
    observed = {}

    def route_candidate_handler(*, foundry, scope, artifacts, request, checkpoint):
        observed["scope"] = scope
        observed["artifacts"] = artifacts
        observed["foundry"] = foundry
        observed["request"] = request
        observed["checkpoint"] = checkpoint
        return {
            "outcome": "continue",
            "checkpoint_updates": {"candidate": "candidate-1"},
            "artifact_refs": [],
            "run_ids": [],
            "detail": {"stage": "route_candidate"},
        }

    stage_executor = create_tenant_scoped_gazette_stage_executor(
        connection_factory=lambda: None,
        runtime_root=lambda scope: tmp_path / scope.job_id,
        handlers={"route_candidate": route_candidate_handler},
    )
    server = create_worker_gateway_server(
        resolver=Resolver(),
        job_repository=JobRepository(),
        artifact_catalog=ArtifactCatalog(),
        stage_executor=stage_executor,
        stage_effect_ledger=StageEffectLedger(),
        port=0,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        driver = WorkerGatewayGazetteRouteStageDriver(GatewayHttpClient(server))
        result = driver.execute(
            stage="route_candidate",
            request={"route_id": "GN16879-01"},
            checkpoint={"next_stage": "route_candidate"},
            context=WorkerContext(),
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert result.outcome == "continue"
    assert result.checkpoint_updates == {"candidate": "candidate-1"}
    assert observed["scope"].tenant_id == "tenant-1"
    assert observed["scope"].project_id == "project-1"
    assert observed["artifacts"].tenant_id == "tenant-1"
    assert observed["artifacts"].project_id == "project-1"
    assert observed["foundry"].runs.tenant_id == "tenant-1"
    assert observed["foundry"].runs.project_id == "project-1"
    assert observed["foundry"].definitions.tenant_id == "tenant-1"
    assert observed["foundry"].definitions.project_id == "project-1"
    assert observed["foundry"].artifacts is observed["artifacts"]
    assert observed["request"] == {"route_id": "GN16879-01"}
    assert observed["checkpoint"] == {"next_stage": "route_candidate"}
