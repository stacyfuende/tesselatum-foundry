from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from tessellatum_foundry.api.identity import AuthenticatedPrincipal
from tessellatum_foundry.api.jobs_http import create_jobs_server


def valid_gazette_request(route_id="GN-1"):
    return {
        "route_id": route_id,
        "direction": "outbound",
        "source": {
            "publication": "Kenya Gazette",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": route_id,
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Kikuyu Road, Waiyaki Way",
        "stops": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": "origin", "geometry": {"type": "Point", "coordinates": [36.7, -1.2]}, "properties": {}},
                {"type": "Feature", "id": "destination", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {}},
            ],
        },
    }


class Resolver:
    def __init__(self):
        self.principals = {
            "good": AuthenticatedPrincipal(
                issuer="https://identity.example.test/",
                subject="user-a",
                audience="foundry-api",
                tenant_id="tenant-a",
                project_id="project-a",
                actions=frozenset({"jobs:create", "jobs:read", "gazette.review.submit", "gazette.reconciliation.resolve"}),
            ),
            "other-project": AuthenticatedPrincipal(
                issuer="https://identity.example.test/",
                subject="user-b",
                audience="foundry-api",
                tenant_id="tenant-a",
                project_id="project-b",
                actions=frozenset({"jobs:create", "jobs:read"}),
            ),
            "no-create": AuthenticatedPrincipal(
                issuer="https://identity.example.test/",
                subject="user-c",
                audience="foundry-api",
                tenant_id="tenant-a",
                project_id="project-a",
                actions=frozenset({"jobs:read"}),
            ),
        }

    def resolve(self, bearer_token):
        return self.principals.get(bearer_token)


class MemoryJobs:
    def __init__(self):
        self.rows = {}
        self.scopes = []
        self.next_job_number = 1

    def create(self, *, tenant_id, project_id, operation, idempotency_key, request):
        self.scopes.append((tenant_id, project_id))
        job_id = f"job:test-{self.next_job_number}"
        self.next_job_number += 1
        job = {
            "job_id": job_id,
            "tenant_id": tenant_id,
            "project_id": project_id,
            "operation": operation,
            "status": "queued",
            "request": request,
        }
        self.rows[job["job_id"]] = job
        return job, True

    def create_authenticated(self, *, tenant_id, project_id, operation, idempotency_key, request):
        # Test double models the DB check: the supplied scope is accepted only
        # because this fixture's authenticated application identity matches it.
        return self.create(
            tenant_id=tenant_id,
            project_id=project_id,
            operation=operation,
            idempotency_key=idempotency_key,
            request=request,
        )

    def list_recent(self, *, tenant_id, project_id, limit=50):
        self.scopes.append((tenant_id, project_id))
        return [job for job in self.rows.values() if (job["tenant_id"], job["project_id"]) == (tenant_id, project_id)][:limit]

    def get(self, *, tenant_id, project_id, job_id):
        job = self.rows.get(job_id)
        if not job or (job["tenant_id"], job["project_id"]) != (tenant_id, project_id):
            raise FileNotFoundError(job_id)
        return job

    def list_events(self, *, tenant_id, project_id, job_id):
        self.get(tenant_id=tenant_id, project_id=project_id, job_id=job_id)
        return [{"event_type": "job_queued"}]


@pytest.fixture
def api():
    resolver = Resolver()
    repository = MemoryJobs()
    server = create_jobs_server(
        principal_resolver=resolver,
        repository=repository,
        host="127.0.0.1",
        port=0,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", repository
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def request(api, method, path, *, token="good", payload=None, idempotency="test-key"):
    base_url, _ = api
    headers = {"Authorization": f"Bearer {token}"}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
        headers["Idempotency-Key"] = idempotency
    req = urllib.request.Request(base_url + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_job_creation_uses_only_trusted_principal_scope(api):
    status, result = request(
        api,
        "POST",
        "/v1/jobs",
        payload={"operation": "gazette.route.reconstruct", "request": valid_gazette_request("GN-1")},
    )

    assert status == 201
    assert result["job"]["tenant_id"] == "tenant-a"
    assert result["job"]["project_id"] == "project-a"
    assert api[1].scopes == [("tenant-a", "project-a")]


@pytest.mark.parametrize(
    "payload",
    [
        {"operation": "gazette.route.reconstruct", "request": {}, "tenant_id": "tenant-b"},
        {"operation": "gazette.route.reconstruct", "request": {}, "project_id": "project-b"},
    ],
)
def test_job_creation_rejects_incomplete_gazette_request_before_persisting(api):
    status, result = request(
        api,
        "POST",
        "/v1/jobs",
        payload={"operation": "gazette.route.reconstruct", "request": {"route_id": "GN-1"}},
    )
    assert status == 400
    assert result["error"]["code"] == "invalid_request"
    assert api[1].rows == {}
    assert api[1].scopes == []


@pytest.mark.parametrize(
    "payload",
    [
        {"operation": "gazette.route.reconstruct", "request": {}, "tenant_id": "tenant-b"},
        {"operation": "gazette.route.reconstruct", "request": {}, "project_id": "project-b"},
    ],
)
def test_job_creation_rejects_caller_supplied_scope(api, payload):
    status, result = request(api, "POST", "/v1/jobs", payload=payload)

    assert status == 403
    assert result["error"]["code"] == "forbidden"
    assert api[1].scopes == []


def test_job_creation_rejects_invalid_credentials_and_missing_action(api):
    status, _ = request(api, "POST", "/v1/jobs", token="expired", payload={
        "operation": "gazette.route.reconstruct", "request": {},
    })
    assert status == 401

    status, _ = request(api, "POST", "/v1/jobs", token="no-create", payload={
        "operation": "gazette.route.reconstruct", "request": {},
    })
    assert status == 403


def test_recent_job_list_is_authenticated_and_project_scoped(api):
    request(api, "POST", "/v1/jobs", payload={"operation": "gazette.route.reconstruct", "request": {"route_id": "GN-1"}})
    status, result = request(api, "GET", "/v1/jobs?limit=10")
    assert status == 200 and len(result["jobs"]) == 1
    assert result["jobs"][0]["project_id"] == "project-a"
    assert api[1].scopes[-1] == ("tenant-a", "project-a")
    status, denied = request(api, "GET", "/v1/jobs", token="expired")
    assert status == 401 and denied["error"]["code"] == "unauthorized"
    status, invalid = request(api, "GET", "/v1/jobs?limit=1000")
    assert status == 400 and invalid["error"]["code"] == "invalid_request"

def test_recent_job_list_does_not_leak_jobs_between_projects(api):
    request(
        api,
        "POST",
        "/v1/jobs",
        payload={"operation": "gazette.route.reconstruct", "request": valid_gazette_request("PROJECT-A")},
        idempotency="project-a",
    )
    request(
        api,
        "POST",
        "/v1/jobs",
        token="other-project",
        payload={"operation": "gazette.route.reconstruct", "request": valid_gazette_request("PROJECT-B")},
        idempotency="project-b",
    )

    status_a, result_a = request(api, "GET", "/v1/jobs", token="good")
    status_b, result_b = request(api, "GET", "/v1/jobs", token="other-project")

    assert status_a == status_b == 200
    assert [job["request"]["route_id"] for job in result_a["jobs"]] == ["PROJECT-A"]
    assert [job["request"]["route_id"] for job in result_b["jobs"]] == ["PROJECT-B"]


def test_job_and_event_reads_are_project_scoped(api):
    created, result = request(
        api,
        "POST",
        "/v1/jobs",
        payload={"operation": "gazette.route.reconstruct", "request": valid_gazette_request()},
    )
    assert created == 201
    job_id = result["job"]["job_id"]

    status, job = request(api, "GET", f"/v1/jobs/{job_id}")
    assert status == 200 and job["job"]["project_id"] == "project-a"

    status, events = request(api, "GET", f"/v1/jobs/{job_id}/events")
    assert status == 200 and events["events"][0]["event_type"] == "job_queued"

    status, missing = request(api, "GET", f"/v1/jobs/{job_id}", token="other-project")
    assert status == 404 and missing["error"]["code"] == "job_not_found"


def test_job_creation_requires_idempotency_key(api):
    base_url, _ = api
    req = urllib.request.Request(
        base_url + "/v1/jobs",
        data=json.dumps({"operation": "test", "request": {}}).encode(),
        headers={"Authorization": "Bearer good", "Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(req, timeout=5)
    assert error.value.code == 400



def test_review_resume_endpoint_fails_closed_without_artifact_verifier(api):
    status, result = request(
        api,
        "POST",
        "/v1/jobs/job:test-1/review",
        payload={
            "queue_artifact": {"artifact_id": "queue-1", "version": "1.0.0", "checksum": "a" * 64},
            "decision_artifact": {"artifact_id": "decision-1", "version": "1.0.0", "checksum": "b" * 64},
        },
    )

    assert status == 503
    assert result["error"]["code"] == "review_verifier_unavailable"



def test_review_resume_fails_closed_without_database_assertion_signer():
    class Verifier:
        def verify_reference(self, *args, **kwargs):
            raise AssertionError("Artifact verification must not run without a signer.")

    resolver = Resolver()
    repository = MemoryJobs()
    server = create_jobs_server(
        principal_resolver=resolver,
        repository=repository,
        artifact_verifier=Verifier(),
        reviewer_assertion_signer=None,
        host="127.0.0.1",
        port=0,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    api = (f"http://127.0.0.1:{server.server_address[1]}", repository)
    try:
        status, result = request(
            api,
            "POST",
            "/v1/jobs/job:review/review",
            payload={
                "queue_artifact": {
                    "artifact_id": "queue-1", "version": "1.0.0", "checksum": "a" * 64
                },
                "decision_artifact": {
                    "artifact_id": "decision-1", "version": "1.0.0", "checksum": "b" * 64
                },
            },
        )
        assert status == 503
        assert result["error"]["code"] == "review_signer_unavailable"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_review_resume_checks_authorization_before_verifier_configuration(api):
    payload = {
        "queue_artifact": {"artifact_id": "queue-1", "version": "1.0.0", "checksum": "a" * 64},
        "decision_artifact": {"artifact_id": "decision-1", "version": "1.0.0", "checksum": "b" * 64},
    }

    status, result = request(
        api, "POST", "/v1/jobs/job:test-1/review", token="expired", payload=payload
    )
    assert status == 401
    assert result["error"]["code"] == "unauthorized"

    status, result = request(
        api, "POST", "/v1/jobs/job:test-1/review", token="no-create", payload=payload
    )
    assert status == 403
    assert result["error"]["code"] == "forbidden"



def test_stage_effect_reconciliation_fails_closed_without_evidence_verifier(api):
    status, result = request(
        api,
        "POST",
        "/v1/stage-effects/effect:test/reconciliation",
        payload={"evidence": {
            "method": "provider_receipt",
            "reference": "provider-123",
            "artifact_id": "artifact:proof",
            "version": "1.0.0",
            "checksum": "a" * 64,
        }},
    )
    assert status == 503
    assert result["error"]["code"] == "reconciliation_verifier_unavailable"


def test_stage_effect_reconciliation_fails_closed_without_assertion_signer():
    class Verifier:
        def verify_and_extract(self, *args, **kwargs):
            raise AssertionError("Evidence verification must not run without a signer.")

    resolver = Resolver()
    repository = MemoryJobs()
    server = create_jobs_server(
        principal_resolver=resolver,
        repository=repository,
        stage_effect_repository=object(),
        reconciliation_evidence_verifier=Verifier(),
        reconciliation_assertion_signer=None,
        host="127.0.0.1",
        port=0,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    api = (f"http://127.0.0.1:{server.server_address[1]}", repository)
    try:
        status, result = request(
            api,
            "POST",
            "/v1/stage-effects/effect:test/reconciliation",
            payload={"evidence": {
                "method": "provider_receipt",
                "reference": "provider-123",
                "artifact_id": "artifact:proof",
                "version": "1.0.0",
                "checksum": "a" * 64,
            }},
        )
        assert status == 503
        assert result["error"]["code"] == "reconciliation_signer_unavailable"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
