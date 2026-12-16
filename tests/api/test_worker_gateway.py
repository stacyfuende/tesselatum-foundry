from __future__ import annotations

import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from tessellatum_foundry.api.worker_gateway import (
    WorkerGatewayConfigurationError,
    create_worker_gateway_server,
)
from tessellatum_foundry.api.worker_identity import AuthenticatedWorker
from tessellatum_foundry.execution.stage_effects import (
    StageEffectConflict,
    StageEffectInProgress,
    StageEffectReconciliationRequired,
)



class StageEffectLedger:
    def __init__(self):
        self.effects = {}
        self.begin_calls = []
        self.complete_calls = []

    def begin(self, *, tenant_id, project_id, job_id, worker_id, operation, stage,
              idempotency_key, request, lease_seconds):
        self.begin_calls.append({
            "tenant_id": tenant_id, "project_id": project_id, "job_id": job_id,
            "worker_id": worker_id, "operation": operation, "stage": stage,
        })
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
        self.complete_calls.append({
            "job_id": job_id, "worker_id": worker_id, "operation": operation,
        })
        for effect in self.effects.values():
            if effect["effect_id"] == effect_id and effect["execution_token"] == execution_token:
                effect["status"] = "succeeded"
                effect["result"] = result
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
        if token == "valid-machine-token":
            return AuthenticatedWorker(
                issuer="https://workers.example.test/",
                subject="gazette-worker",
                audience="foundry-worker-api",
                worker_id="worker-01",
                operations=frozenset({"gazette.route.reconstruct"}),
            )
        return None


class JobRepository:
    def __init__(self, job=None):
        self.job = job or {
            "job_id": "job-123", "worker_id": "worker-01",
            "tenant_id": "tenant-1", "project_id": "project-1",
            "operation": "gazette.route.reconstruct", "status": "running",
            "checkpoint": {"next_stage": "route_candidate"},
        }

    def get_claimed_job(self, *, job_id, worker_id):
        if self.job is None or self.job["job_id"] != job_id or self.job["worker_id"] != worker_id:
            raise FileNotFoundError("No active claim.")
        return self.job


class ArtifactCatalog:
    def _scope(self, tenant_id, project_id):
        if not tenant_id or not project_id:
            raise ValueError("scope required")
        return tenant_id, project_id

    def put(self, **kwargs):
        raise NotImplementedError

    def get(self, **kwargs):
        raise NotImplementedError

    def read_bytes(self, **kwargs):
        raise NotImplementedError


@pytest.fixture
def gateway():
    calls = []
    def execute(*, scope, artifacts, payload):
        calls.append((scope, artifacts, payload))
        return {"stage": scope.stage, "accepted": True}
    ledger = StageEffectLedger()
    server = create_worker_gateway_server(
        resolver=Resolver(), job_repository=JobRepository(),
        artifact_catalog=ArtifactCatalog(), stage_executor=execute,
        stage_effect_ledger=ledger,
    )
    server.stage_effect_ledger = ledger
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def request(server, *, token="valid-machine-token", stage="route_candidate",
            job_id="job-123", payload=None, method="POST", headers=None):
    body = json.dumps(payload if payload is not None else {"route_id": "GN16879-01"}).encode()
    request_headers = {
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        **(headers or {}),
    }
    req = Request(
        f"http://127.0.0.1:{server.server_port}/v1/internal/jobs/{job_id}/stages/{stage}",
        data=body if method == "POST" else None,
        headers=request_headers, method=method,
    )
    try:
        with urlopen(req, timeout=3) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


def test_authorized_worker_stage_receives_job_derived_scope_and_artifact_store(gateway):
    server, calls = gateway
    status, body = request(server)
    assert status == 200
    assert body == {"status": "stage_completed", "result": {"stage": "route_candidate", "accepted": True}}
    scope, artifacts, payload = calls[0]
    assert (scope.tenant_id, scope.project_id) == ("tenant-1", "project-1")
    assert (artifacts.tenant_id, artifacts.project_id) == ("tenant-1", "project-1")
    assert scope.idempotency_key == "job-123:route_candidate"
    assert payload["route_id"] == "GN16879-01"
    assert server.stage_effect_ledger.begin_calls == [{
        "tenant_id": "tenant-1", "project_id": "project-1",
        "job_id": "job-123", "worker_id": "worker-01",
        "operation": "gazette.route.reconstruct.gateway",
        "stage": "route_candidate",
    }]
    assert server.stage_effect_ledger.complete_calls == [{
        "job_id": "job-123", "worker_id": "worker-01",
        "operation": "gazette.route.reconstruct.gateway",
    }]



def test_repeated_gateway_request_replays_cached_result_without_reexecuting(gateway):
    server, calls = gateway
    status, first = request(server)
    replay_status, replay = request(server)
    assert status == replay_status == 200
    assert replay == first
    assert len(calls) == 1


def test_gateway_idempotency_key_rejects_changed_payload(gateway):
    server, calls = gateway
    status, _ = request(server, payload={"route_id": "GN16879-01"})
    assert status == 200
    conflict_status, body = request(server, payload={"route_id": "GN16879-02"})
    assert conflict_status == 409
    assert body["error"]["code"] == "stage_idempotency_conflict"
    assert len(calls) == 1


def test_invalid_worker_credential_is_rejected_before_executor(gateway):
    server, calls = gateway
    status, body = request(server, token="forged")
    assert status == 401
    assert body["error"]["code"] == "invalid_worker_credential"
    assert calls == []


def test_wrong_or_expired_job_claim_is_not_dispatched(gateway):
    server, calls = gateway
    status, _ = request(server, job_id="another-job")
    assert status == 404
    assert calls == []


def test_stage_must_match_current_checkpoint(gateway):
    server, calls = gateway
    status, body = request(server, stage="reconstruction")
    assert status == 403
    assert body["error"]["code"] == "worker_stage_forbidden"
    assert calls == []


@pytest.mark.parametrize("payload", [
    {"tenant_id": "attacker-tenant"},
    {"nested": {"project_id": "attacker-project"}},
    {"details": [{"worker_id": "attacker-worker"}]},
])
def test_nested_scope_overrides_are_rejected(gateway, payload):
    server, calls = gateway
    status, _ = request(server, payload=payload)
    assert status == 403
    assert calls == []


def test_unknown_route_and_non_post_method_are_not_dispatched(gateway):
    server, calls = gateway
    status, _ = request(server, stage="unknown")
    assert status == 403
    status, _ = request(server, method="GET")
    assert status == 405
    assert calls == []


def test_gateway_rejects_missing_trusted_dependencies():
    with pytest.raises(WorkerGatewayConfigurationError):
        create_worker_gateway_server(
            resolver=Resolver(), job_repository=JobRepository(),
            artifact_catalog=ArtifactCatalog(), stage_executor=None,
            stage_effect_ledger=StageEffectLedger(),
        )
