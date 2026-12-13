"""Tenant-scoped immutable Artifact content HTTP boundary.

Unlike the legacy single-service-token network API, this boundary resolves a
verified user principal and reads only within that principal's tenant/project.
"""
from __future__ import annotations

import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlsplit

from tessellatum_foundry.api.identity import (
    AuthenticationError,
    AuthorizationError,
    PrincipalResolver,
    resolve_principal,
)
from tessellatum_foundry.storage.artifact_catalog import ArtifactIntegrityError

_ARTIFACT_PATH = re.compile(r"^/v1/artifacts/([^/]+)/([^/]+)/content$")
_ALLOWED_MEDIA_TYPES = frozenset({
    "application/json",
    "application/vnd.tessellatum.spatial-feature-collection+json",
})


def create_artifact_content_server(
    *,
    principal_resolver: PrincipalResolver,
    artifact_catalog: Any,
    host: str = "127.0.0.1",
    port: int = 8082,
    max_concurrency: int = 8,
) -> ThreadingHTTPServer:
    """Create a tenant-scoped, read-only Artifact content API."""
    if principal_resolver is None or not callable(getattr(principal_resolver, "resolve", None)):
        raise ValueError("A trusted PrincipalResolver is required.")
    if not all(callable(getattr(artifact_catalog, name, None)) for name in ("get", "read_bytes")):
        raise ValueError("A tenant-scoped Artifact catalog is required.")
    if (
        not isinstance(max_concurrency, int) or isinstance(max_concurrency, bool)
        or not 1 <= max_concurrency <= 64
    ):
        raise ValueError("max_concurrency must be an integer between 1 and 64.")

    class Handler(BaseHTTPRequestHandler):
        server_version = "FoundryArtifactContentAPI/1.0"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _json(self, status: int, payload: dict[str, Any]) -> None:
            import json
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            match = _ARTIFACT_PATH.fullmatch(urlsplit(self.path).path)
            if match is None:
                self._json(404, {"error": {"code": "not_found"}})
                return
            artifact_id, version = (unquote(part) for part in match.groups())
            if (
                not artifact_id or not version
                or len(artifact_id) > 255 or len(version) > 128
                or any(char in artifact_id + version for char in "/\\\\")
                or any(ord(char) < 32 for char in artifact_id + version)
            ):
                self._json(400, {"error": {"code": "invalid_artifact_reference"}})
                return
            try:
                principal = resolve_principal(
                    principal_resolver,
                    self.headers.get("Authorization"),
                    action="artifacts:read",
                )
                record = artifact_catalog.get(
                    tenant_id=principal.tenant_id,
                    project_id=principal.project_id,
                    artifact_id=artifact_id,
                    version=version,
                )
                artifact = record.get("artifact") if isinstance(record, dict) else None
                if not isinstance(artifact, dict):
                    raise ValueError("Artifact catalog returned an invalid record.")
                media_type = artifact.get("media_type")
                if media_type not in _ALLOWED_MEDIA_TYPES:
                    self._json(415, {"error": {"code": "unsupported_artifact_type"}})
                    return
                content = artifact_catalog.read_bytes(
                    tenant_id=principal.tenant_id,
                    project_id=principal.project_id,
                    artifact_id=artifact_id,
                    version=version,
                )
                if not isinstance(content, bytes):
                    raise ArtifactIntegrityError("Artifact store returned invalid content bytes.")
                self.send_response(200)
                self.send_header("Content-Type", f"{media_type}; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Artifact-Id", artifact["artifact_id"])
                self.send_header("X-Artifact-Version", artifact["version"])
                self.send_header("X-Artifact-Checksum", artifact["checksum"]["value"])
                self.end_headers()
                self.wfile.write(content)
            except AuthenticationError as error:
                self._json(401, {"error": {"code": "unauthorized", "message": str(error)}})
            except AuthorizationError as error:
                self._json(403, {"error": {"code": "forbidden", "message": str(error)}})
            except FileNotFoundError:
                self._json(404, {"error": {"code": "artifact_not_found"}})
            except ArtifactIntegrityError:
                self._json(422, {"error": {"code": "artifact_integrity_check_failed"}})
            except Exception:
                self._json(500, {"error": {"code": "internal_error"}})

    class BoundedHTTPServer(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 16

        def __init__(self, address, handler):
            import threading
            self._slots = threading.BoundedSemaphore(max_concurrency)
            super().__init__(address, handler)

        def process_request(self, request, client_address):
            if not self._slots.acquire(blocking=False):
                try:
                    request.sendall(
                        b"HTTP/1.1 503 Service Unavailable\\r\\n"
                        b"Connection: close\\r\\n"
                        b"Retry-After: 2\\r\\n"
                        b"Content-Length: 0\\r\\n\\r\\n"
                    )
                except OSError:
                    pass
                self.shutdown_request(request)
                return
            try:
                super().process_request(request, client_address)
            except Exception:
                self._slots.release()
                raise

        def process_request_thread(self, request, client_address):
            try:
                super().process_request_thread(request, client_address)
            finally:
                self._slots.release()

    return BoundedHTTPServer((host, port), Handler)
