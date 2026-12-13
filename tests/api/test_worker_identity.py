import pytest

from tessellatum_foundry.api.identity import AuthenticationError, AuthorizationError
from tessellatum_foundry.api.worker_identity import (
    AuthenticatedWorker,
    authorize_gazette_stage,
    resolve_worker,
)


class FakeWorkerResolver:
    def __init__(self, worker):
        self.worker = worker
        self.token = None

    def resolve(self, bearer_token):
        self.token = bearer_token
        return self.worker


class FakeClaimedJobRepository:
    def __init__(self, job):
        self.job = job
        self.lookup = None

    def get_claimed_job(self, *, job_id, worker_id):
        self.lookup = (job_id, worker_id)
        if self.job is None:
            raise FileNotFoundError("No active claim.")
        return self.job


def worker(*, operations=frozenset({"gazette.route.reconstruct"})):
    return AuthenticatedWorker(
        issuer="https://workers.example.test/",
        subject="gazette-worker",
        audience="foundry-internal-api",
        worker_id="worker-01",
        operations=operations,
    )


def claimed_job(**overrides):
    return {
        "tenant_id": "tenant-authoritative",
        "project_id": "project-authoritative",
        "job_id": "job-123",
        "worker_id": "worker-01",
        "status": "running",
        "operation": "gazette.route.reconstruct",
        "checkpoint": {"next_stage": "route_candidate"},
        **overrides,
    }


def test_worker_credential_resolves_machine_identity():
    resolver = FakeWorkerResolver(worker())
    assert resolve_worker(resolver, "Bearer opaque-machine-token").worker_id == "worker-01"
    assert resolver.token == "opaque-machine-token"


@pytest.mark.parametrize("header", [None, "Basic token", "Bearer", "Bearer  token"])
def test_worker_authentication_rejects_invalid_header(header):
    with pytest.raises(AuthenticationError):
        resolve_worker(FakeWorkerResolver(worker()), header)


def test_worker_authentication_fails_closed_for_unknown_or_wrong_principal():
    with pytest.raises(AuthenticationError):
        resolve_worker(FakeWorkerResolver(None), "Bearer unknown")
    with pytest.raises(AuthenticationError):
        resolve_worker(FakeWorkerResolver(object()), "Bearer wrong-type")


def test_stage_scope_is_derived_from_live_claim_not_request_fields():
    repository = FakeClaimedJobRepository(claimed_job())
    scope = authorize_gazette_stage(
        resolver=FakeWorkerResolver(worker()),
        repository=repository,
        authorization="Bearer machine-token",
        job_id="job-123",
        operation="gazette.route.reconstruct",
        stage="route_candidate",
    )
    assert repository.lookup == ("job-123", "worker-01")
    assert scope.tenant_id == "tenant-authoritative"
    assert scope.project_id == "project-authoritative"
    assert scope.idempotency_key == "job-123:route_candidate"


def test_worker_cannot_execute_job_owned_by_another_worker():
    repository = FakeClaimedJobRepository(None)
    with pytest.raises(FileNotFoundError):
        authorize_gazette_stage(
            resolver=FakeWorkerResolver(worker()),
            repository=repository,
            authorization="Bearer machine-token",
            job_id="job-123",
            operation="gazette.route.reconstruct",
            stage="route_candidate",
        )


def test_worker_cannot_expand_operation_authority():
    with pytest.raises(AuthorizationError):
        authorize_gazette_stage(
            resolver=FakeWorkerResolver(worker(operations=frozenset({"vector.buffer"}))),
            repository=FakeClaimedJobRepository(claimed_job()),
            authorization="Bearer machine-token",
            job_id="job-123",
            operation="gazette.route.reconstruct",
            stage="route_candidate",
        )


def test_worker_cannot_skip_or_repeat_a_stage():
    with pytest.raises(AuthorizationError):
        authorize_gazette_stage(
            resolver=FakeWorkerResolver(worker()),
            repository=FakeClaimedJobRepository(claimed_job()),
            authorization="Bearer machine-token",
            job_id="job-123",
            operation="gazette.route.reconstruct",
            stage="reconstruction",
        )


def test_worker_cannot_claim_scope_from_untrusted_job_fields():
    repository = FakeClaimedJobRepository(
        claimed_job(tenant_id="", project_id="project-attacker")
    )
    with pytest.raises(AuthorizationError):
        authorize_gazette_stage(
            resolver=FakeWorkerResolver(worker()),
            repository=repository,
            authorization="Bearer machine-token",
            job_id="job-123",
            operation="gazette.route.reconstruct",
            stage="route_candidate",
        )
