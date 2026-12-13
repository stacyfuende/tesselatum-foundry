from __future__ import annotations
import pytest
from tessellatum_foundry.api.identity import AuthorizationError
from tessellatum_foundry.api.worker_identity import AuthenticatedWorker, WorkerStageAuthorizer

class Resolver:
    def resolve(self, token):
        assert token == "machine-token"
        return AuthenticatedWorker("issuer", "subject", "foundry", "worker-1", frozenset({"gazette.route.reconstruct"}))

class Jobs:
    def get_claimed_job(self, *, job_id, worker_id):
        assert (job_id, worker_id) == ("job-1", "worker-1")
        return {"job_id": job_id, "worker_id": worker_id, "status": "running",
                "operation": "gazette.route.reconstruct", "tenant_id": "tenant-from-db",
                "project_id": "project-from-db", "checkpoint": {"next_stage": "route_candidate"}}

class Catalog:
    def _scope(self, tenant_id, project_id): return tenant_id, project_id
    def put(self, **kwargs): raise NotImplementedError
    def get(self, **kwargs): raise NotImplementedError
    def read_bytes(self, **kwargs): raise NotImplementedError

def authorizer():
    return WorkerStageAuthorizer(resolver=Resolver(), repository=Jobs(), artifact_catalog=Catalog())

def test_authorization_returns_job_derived_scope_and_bound_artifact_store():
    result = authorizer().authorize(authorization="Bearer machine-token", job_id="job-1",
        operation="gazette.route.reconstruct", stage="route_candidate", request_payload={"route_id": "GN16879-01"})
    assert result.scope.tenant_id == "tenant-from-db"
    assert result.scope.project_id == "project-from-db"
    assert result.scope.idempotency_key == "job-1:route_candidate"
    assert result.artifacts.tenant_id == "tenant-from-db"
    assert result.artifacts.project_id == "project-from-db"

@pytest.mark.parametrize("field", ["tenant_id", "project_id"])
def test_request_cannot_override_authoritative_job_scope(field):
    with pytest.raises(AuthorizationError):
        authorizer().authorize(authorization="Bearer machine-token", job_id="job-1",
            operation="gazette.route.reconstruct", stage="route_candidate", request_payload={field: "attacker"})

def test_request_scope_is_not_accepted_even_when_value_matches():
    with pytest.raises(AuthorizationError):
        authorizer().authorize(authorization="Bearer machine-token", job_id="job-1",
            operation="gazette.route.reconstruct", stage="route_candidate", request_payload={"tenant_id": "tenant-from-db"})

def test_unexpected_stage_fails_before_artifact_store_is_created():
    with pytest.raises(AuthorizationError):
        authorizer().authorize(authorization="Bearer machine-token", job_id="job-1",
            operation="gazette.route.reconstruct", stage="report", request_payload={})
