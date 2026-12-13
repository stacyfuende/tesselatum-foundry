from __future__ import annotations

import hashlib
import json
import threading
import urllib.error
import urllib.parse
import urllib.request

from tessellatum_foundry.api.artifacts_http import create_artifact_content_server
from tessellatum_foundry.api.identity import AuthenticatedPrincipal


class FakeResolver:
    def resolve(self, bearer_token):
        if bearer_token == "valid-a":
            return AuthenticatedPrincipal(
                issuer="https://issuer.test/",
                subject="user-a",
                audience="foundry",
                tenant_id="tenant-a",
                project_id="project-a",
                actions=frozenset({"artifacts:read"}),
            )
        if bearer_token == "valid-b":
            return AuthenticatedPrincipal(
                issuer="https://issuer.test/",
                subject="user-b",
                audience="foundry",
                tenant_id="tenant-a",
                project_id="project-b",
                actions=frozenset({"artifacts:read"}),
            )
        if bearer_token == "no-artifact-permission":
            return AuthenticatedPrincipal(
                issuer="https://issuer.test/",
                subject="user-c",
                audience="foundry",
                tenant_id="tenant-a",
                project_id="project-a",
                actions=frozenset({"jobs:read"}),
            )
        return None


class FakeCatalog:
    def __init__(self):
        self.payload = {"artifact_role": "gazette_route_review_queue", "items": ["road-1"]}
        self.content = json.dumps(self.payload, separators=(",", ":")).encode()
        self.calls = []

    def get(self, *, tenant_id, project_id, artifact_id, version):
        self.calls.append((tenant_id, project_id, artifact_id, version))
        if (tenant_id, project_id, artifact_id, version) != (
            "tenant-a", "project-a", "review.queue", "1.0.0"
        ):
            raise FileNotFoundError()
        return {"artifact": {
            "artifact_id": artifact_id,
            "version": version,
            "media_type": "application/json",
            "checksum": {"algorithm": "sha256", "value": hashlib.sha256(self.content).hexdigest()},
        }}

    def read_bytes(self, *, tenant_id, project_id, artifact_id, version):
        self.get(tenant_id=tenant_id, project_id=project_id, artifact_id=artifact_id, version=version)
        return self.content


def get(base_url, token, artifact_id="review.queue", version="1.0.0"):
    path = (
        f"/v1/artifacts/{urllib.parse.quote(artifact_id, safe='')}/"
        f"{urllib.parse.quote(version, safe='')}/content"
    )
    request = urllib.request.Request(
        base_url + path,
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def start(tmp_path):
    catalog = FakeCatalog()
    server = create_artifact_content_server(
        principal_resolver=FakeResolver(),
        artifact_catalog=catalog,
        host="127.0.0.1",
        port=0,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return catalog, server, thread, f"http://127.0.0.1:{server.server_address[1]}"


def stop(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def test_artifact_content_is_read_only_and_scoped_to_authenticated_project(tmp_path):
    catalog, server, thread, base_url = start(tmp_path)
    try:
        status, headers, content = get(base_url, "valid-a")
        other_project_status, _, _ = get(base_url, "valid-b")
    finally:
        stop(server, thread)

    assert status == 200
    assert json.loads(content) == catalog.payload
    assert headers["X-Artifact-Id"] == "review.queue"
    assert headers["X-Artifact-Version"] == "1.0.0"
    assert headers["X-Artifact-Checksum"] == hashlib.sha256(content).hexdigest()
    assert headers["Cache-Control"] == "no-store"
    assert other_project_status == 404
    assert all(call[1] == "project-a" for call in catalog.calls[:2])
    assert catalog.calls[2][1] == "project-b"


def test_artifact_content_requires_valid_identity_and_explicit_permission(tmp_path):
    _, server, thread, base_url = start(tmp_path)
    try:
        invalid_status, _, invalid_body = get(base_url, "expired")
        forbidden_status, _, forbidden_body = get(base_url, "no-artifact-permission")
    finally:
        stop(server, thread)

    assert invalid_status == 401
    assert json.loads(invalid_body)["error"]["code"] == "unauthorized"
    assert forbidden_status == 403
    assert json.loads(forbidden_body)["error"]["code"] == "forbidden"


def test_artifact_content_rejects_unknown_versions(tmp_path):
    _, server, thread, base_url = start(tmp_path)
    try:
        missing_status, _, missing_body = get(base_url, "valid-a", version="9.9.9")
    finally:
        stop(server, thread)

    assert missing_status == 404
    assert json.loads(missing_body)["error"]["code"] == "artifact_not_found"


def test_artifact_content_rejects_unsupported_media_type(tmp_path):
    catalog, server, thread, base_url = start(tmp_path)
    original_get = catalog.get

    def unsupported_get(**kwargs):
        record = original_get(**kwargs)
        record["artifact"]["media_type"] = "text/plain"
        return record

    catalog.get = unsupported_get
    try:
        status, _, body = get(base_url, "valid-a")
    finally:
        stop(server, thread)

    assert status == 415
    assert json.loads(body)["error"]["code"] == "unsupported_artifact_type"
