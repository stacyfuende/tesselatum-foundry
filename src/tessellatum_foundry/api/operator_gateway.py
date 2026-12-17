"""Single-origin reverse proxy for the private Foundry operator APIs.

Only the proxy is exposed by the host. Jobs, Artifact and review HTTP servers
remain bound to loopback; this gateway has a strict path/method allowlist,
bounded bodies/responses, no CORS, and no credential or body logging.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

_MAX_REQUEST_BYTES = 256 * 1024
_MAX_RESPONSE_BYTES = 64 * 1024 * 1024
_ALLOWED_UPSTREAMS = frozenset({"jobs", "artifacts", "reviews"})
_SAFE_ID = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._:-]{1,255}$")
_SAFE_VERSION = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9.+_-]{1,128}$")


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A loopback API must never redirect an end-user bearer token elsewhere.
        return None


def _upstream_for(method: str, path: str) -> str | None:
    """Return one fixed internal upstream for an exact method/path family."""
    parsed = urlsplit(path)
    pathname = parsed.path
    # Browser clients encode reserved characters such as the colon in
    # durable Job IDs. Decode each segment once before applying the allowlist,
    # while rejecting encoded path separators so an ID cannot escape its slot.
    parts = [unquote(part) for part in pathname.split("/")]
    if any("/" in part or "\\" in part for part in parts):
        return None
    if method == "GET":
        if pathname == "/v1/jobs":
            return "jobs"
        if (
            len(parts) == 4 and parts[1:3] == ["v1", "jobs"]
            and _SAFE_ID.fullmatch(parts[3])
        ):
            return "jobs"
        if (
            len(parts) == 5 and parts[1:3] == ["v1", "jobs"]
            and _SAFE_ID.fullmatch(parts[3]) and parts[4] == "events"
        ):
            return "jobs"
        if (
            len(parts) == 6 and parts[1:3] == ["v1", "artifacts"]
            and _SAFE_ID.fullmatch(parts[3]) and _SAFE_VERSION.fullmatch(parts[4])
            and parts[5] == "content"
        ):
            return "artifacts"
    if method == "POST":
        if pathname == "/v1/jobs":
            return "jobs"
        if (
            len(parts) == 5 and parts[1:3] == ["v1", "jobs"]
            and _SAFE_ID.fullmatch(parts[3]) and parts[4] == "review"
        ):
            return "jobs"
        if (
            len(parts) == 5 and parts[1:3] == ["v1", "stage-effects"]
            and _SAFE_ID.fullmatch(parts[3]) and parts[4] == "reconciliation"
        ):
            return "jobs"
        if pathname == "/v1/reviews/decisions":
            return "reviews"
    return None


def create_operator_gateway_server(
    *,
    upstreams: Mapping[str, tuple[str, int]],
    host: str = "0.0.0.0",
    port: int = 8000,
    max_concurrency: int = 16,
) -> ThreadingHTTPServer:
    """Expose one public API origin while keeping all domain servers private."""
    if not isinstance(upstreams, Mapping) or set(upstreams) != _ALLOWED_UPSTREAMS:
        raise ValueError("Exactly jobs, artifacts and reviews loopback upstreams are required.")
    for name, target in upstreams.items():
        if (
            not isinstance(target, tuple) or len(target) != 2
            or target[0] not in {"127.0.0.1", "::1", "localhost"}
            or not isinstance(target[1], int) or isinstance(target[1], bool)
            or not 1024 <= target[1] <= 65535
        ):
            raise ValueError(f"{name} upstream must be an explicit loopback host and port.")
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError("Public operator port must be between 1 and 65535.")
    if not isinstance(max_concurrency, int) or isinstance(max_concurrency, bool) or not 1 <= max_concurrency <= 64:
        raise ValueError("max_concurrency must be between 1 and 64.")

    class Handler(BaseHTTPRequestHandler):
        server_version = "FoundryOperatorGateway/1.0"
        sys_version = ""

        def log_message(self, format: str, *args) -> None:
            return

        def _json(self, status: int, payload: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(payload)

        def _static(self, filename: str, content_type: str) -> None:
            root = Path(os.environ.get("FOUNDRY_OPERATOR_UI_ROOT", str(Path.cwd() / "viewer" / "operator-console"))).resolve()
            try:
                payload = (root / filename).read_bytes()
            except OSError:
                self._json(404, b'{"error":{"code":"not_found"}}')
                return
            supabase_url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
            parsed = urlsplit(supabase_url)
            connect_origin = (
                parsed.scheme + "://" + parsed.netloc
                if parsed.scheme == "https" and parsed.hostname and not parsed.username
                and not parsed.password and not parsed.query and not parsed.fragment
                else "'none'"
            )
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'self' https://esm.sh; "
                "style-src 'self'; connect-src 'self' " + connect_origin + "; "
                "img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; "
                "form-action 'self'; object-src 'none'",
            )
            self.end_headers()
            self.wfile.write(payload)

        def _public_operator_config(self) -> None:
            # These two values are public browser configuration, not server secrets.
            # Never include database URLs, service-role keys or owner identifiers.
            supabase_url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
            publishable_key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "").strip()
            parsed = urlsplit(supabase_url)
            if (
                parsed.scheme != "https" or not parsed.hostname
                or parsed.username or parsed.password or parsed.path not in {"", "/"}
                or parsed.query or parsed.fragment or len(publishable_key) < 16
            ):
                self._json(503, b'{"error":{"code":"operator_auth_configuration_unavailable"}}')
                return
            payload = json.dumps({
                "supabase_url": supabase_url,
                "publishable_key": publishable_key,
            }, separators=(",", ":")).encode("utf-8")
            self._json(200, payload)

        def _handle(self, method: str) -> None:
            pathname = urlsplit(self.path).path
            if pathname == "/healthz" and method == "GET":
                self._json(200, b'{"status":"ok"}')
                return
            if method == "GET" and pathname in {"/operator", "/operator/"}:
                self._static("index.html", "text/html; charset=utf-8")
                return
            if method == "GET" and pathname == "/operator/operator.css":
                self._static("operator.css", "text/css; charset=utf-8")
                return
            if method == "GET" and pathname == "/operator/operator.js":
                self._static("operator.js", "text/javascript; charset=utf-8")
                return
            if method == "GET" and pathname == "/operator-config":
                self._public_operator_config()
                return
            upstream_name = _upstream_for(method, self.path)
            if upstream_name is None:
                self._json(404, b'{"error":{"code":"not_found"}}')
                return

            body = None
            if method == "POST":
                raw_length = self.headers.get("Content-Length", "")
                if not raw_length.isdecimal() or not 1 <= int(raw_length) <= _MAX_REQUEST_BYTES:
                    self._json(413, b'{"error":{"code":"request_size_invalid"}}')
                    return
                body = self.rfile.read(int(raw_length))
                if len(body) != int(raw_length):
                    self._json(400, b'{"error":{"code":"incomplete_request_body"}}')
                    return

            target_host, target_port = upstreams[upstream_name]
            request_headers = {"Accept": self.headers.get("Accept", "application/json")}
            for header in ("Authorization", "Idempotency-Key", "Content-Type"):
                value = self.headers.get(header)
                if value is not None:
                    request_headers[header] = value
            request = Request(
                f"http://{target_host}:{target_port}{self.path}",
                data=body,
                method=method,
                headers=request_headers,
            )
            try:
                with build_opener(_NoRedirectHandler()).open(request, timeout=30) as response:
                    status = response.status
                    response_headers = response.headers
                    payload = response.read(_MAX_RESPONSE_BYTES + 1)
            except HTTPError as error:
                status = error.code
                response_headers = error.headers
                payload = error.read(_MAX_RESPONSE_BYTES + 1)
            except (URLError, TimeoutError, OSError):
                self._json(503, b'{"error":{"code":"operator_upstream_unavailable"}}')
                return

            if len(payload) > _MAX_RESPONSE_BYTES:
                self._json(502, b'{"error":{"code":"operator_upstream_response_too_large"}}')
                return
            self.send_response(status)
            for header in (
                "Content-Type", "X-Artifact-Id", "X-Artifact-Version", "X-Artifact-Checksum",
            ):
                value = response_headers.get(header) if response_headers else None
                if value is not None:
                    self.send_header(header, value)
            cache_control = response_headers.get("Cache-Control") if response_headers else None
            content_security = response_headers.get("X-Content-Type-Options") if response_headers else None
            self.send_header("Cache-Control", cache_control or "no-store")
            self.send_header("X-Content-Type-Options", content_security or "nosniff")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_PUT(self) -> None:
            self._json(405, b'{"error":{"code":"method_not_allowed"}}')

        def do_DELETE(self) -> None:
            self._json(405, b'{"error":{"code":"method_not_allowed"}}')

        def do_OPTIONS(self) -> None:
            self._json(405, b'{"error":{"code":"method_not_allowed"}}')

    class BoundedServer(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 32

        def __init__(self, address, handler):
            import threading
            self._slots = threading.BoundedSemaphore(max_concurrency)
            super().__init__(address, handler)

        def process_request(self, request, client_address):
            if not self._slots.acquire(blocking=False):
                try:
                    request.sendall(
                        b"HTTP/1.1 503 Service Unavailable\r\n"
                        b"Connection: close\r\n"
                        b"Retry-After: 2\r\n"
                        b"Content-Length: 0\r\n\r\n"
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

    return BoundedServer((host, port), Handler)
