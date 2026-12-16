"""Isolated HTTP gateway for authenticated internal Gazette worker stages.

The gateway is deliberately separate from the legacy service-token GIS API.
It accepts no tenant/project identifiers from callers and requires an explicit
stage executor supplied by the trusted server composition root.
"""
from __future__ import annotations

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote, urlsplit

from tessellatum_foundry.api.identity import AuthenticationError, AuthorizationError
from tessellatum_foundry.api.worker_identity import WorkerPrincipalResolver, WorkerStageAuthorizer
from tessellatum_foundry.execution.stage_effects import (
    PostgresStageEffectLedger,
    StageEffectConflict,
    StageEffectInProgress,
    StageEffectReconciliationRequired,
)
from tessellatum_foundry.storage.artifact_catalog import PostgresArtifactCatalog

_MAX_BODY_BYTES = 2 * 1024 * 1024
_STAGE_PATH = re.compile(r"^/v1/internal/jobs/([^/]+)/stages/([^/]+)$")


class WorkerGatewayConfigurationError(ValueError):
    """The internal gateway lacks a required trusted dependency."""


def create_worker_gateway_server(
    *,
    resolver: WorkerPrincipalResolver,
    job_repository: Any,
    artifact_catalog: PostgresArtifactCatalog,
    stage_executor: Callable[..., dict[str, Any]],
    stage_effect_ledger: PostgresStageEffectLedger,
    host: str = "127.0.0.1",
    port: int = 8081,
    max_body_bytes: int = _MAX_BODY_BYTES,
) -> ThreadingHTTPServer:
    """Create a worker-only HTTP server; never shares the user/service-token handler."""
    if not callable(getattr(resolver, "resolve", None)):
        raise WorkerGatewayConfigurationError("A trusted worker principal resolver is required.")
    if not callable(getattr(job_repository, "get_claimed_job", None)):
        raise WorkerGatewayConfigurationError("A PostgreSQL claimed-Job repository is required.")
    if not callable(stage_executor):
        raise WorkerGatewayConfigurationError("An explicit trusted stage executor is required.")
    if not callable(getattr(stage_effect_ledger, "begin", None)) or not callable(
        getattr(stage_effect_ledger, "complete", None)
    ) or not callable(getattr(stage_effect_ledger, "require_reconciliation", None)):
        raise WorkerGatewayConfigurationError("A durable receiver-side stage-effect ledger is required.")
    if (
        not isinstance(max_body_bytes, int) or isinstance(max_body_bytes, bool)
        or not 1 <= max_body_bytes <= 20 * 1024 * 1024
    ):
        raise WorkerGatewayConfigurationError("max_body_bytes must be between 1 byte and 20 MiB.")

    authorizer = WorkerStageAuthorizer(
        resolver=resolver, repository=job_repository, artifact_catalog=artifact_catalog,
    )

    class Handler(BaseHTTPRequestHandler):
        server_version = "FoundryWorkerGateway/1.0"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, status: int, payload: dict[str, Any]) -> None:
            encoded = json.dumps(
                payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(encoded)

        def _read_payload(self) -> dict[str, Any] | None:
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                self._send(415, {"error": {"code": "unsupported_media_type"}})
                return None
            raw_length = self.headers.get("Content-Length")
            if raw_length is None or not raw_length.isdecimal():
                self._send(411, {"error": {"code": "content_length_required"}})
                return None
            length = int(raw_length)
            if length > max_body_bytes:
                self._send(413, {"error": {"code": "request_too_large"}})
                return None
            try:
                raw = self.rfile.read(length)
                if len(raw) != length:
                    self._send(400, {"error": {"code": "incomplete_request_body"}})
                    return None

                def unique_object(pairs):
                    result = {}
                    for key, value in pairs:
                        if key in result:
                            raise ValueError("duplicate_json_key")
                        result[key] = value
                    return result

                payload = json.loads(
                    raw.decode("utf-8"), object_pairs_hook=unique_object,
                    parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("invalid_number")),
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                self._send(400, {"error": {"code": "invalid_json"}})
                return None
            if not isinstance(payload, dict):
                self._send(400, {"error": {"code": "json_object_required"}})
                return None
            return payload

        def do_POST(self) -> None:
            match = _STAGE_PATH.fullmatch(urlsplit(self.path).path)
            if match is None:
                self._send(404, {"error": {"code": "worker_route_not_found"}})
                return
            job_id, stage = (unquote(item) for item in match.groups())
            if (
                not job_id or len(job_id) > 255 or "/" in job_id or "\\" in job_id
                or any(ord(char) < 32 for char in job_id)
            ):
                self._send(400, {"error": {"code": "invalid_job_reference"}})
                return
            payload = self._read_payload()
            if payload is None:
                return
            try:
                authorized = authorizer.authorize(
                    authorization=self.headers.get("Authorization"),
                    job_id=job_id,
                    operation="gazette.route.reconstruct",
                    stage=stage,
                    request_payload=payload,
                )
                # Separate namespace from the worker's pre-request ledger entry:
                # a lost HTTP response can be replayed here without rerunning the handler.
                intent = stage_effect_ledger.begin(
                    tenant_id=authorized.scope.tenant_id,
                    project_id=authorized.scope.project_id,
                    job_id=authorized.scope.job_id,
                    worker_id=authorized.scope.worker_id,
                    operation="gazette.route.reconstruct.gateway",
                    stage=stage,
                    idempotency_key=authorized.scope.idempotency_key,
                    request=payload,
                    lease_seconds=300,
                )
                if intent.get("replayed") is True:
                    result = intent.get("result")
                    if not isinstance(result, dict):
                        raise RuntimeError("Cached gateway stage result is invalid.")
                    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
                    if len(encoded) > max_body_bytes:
                        self._send(502, {"error": {"code": "stage_result_too_large"}})
                        return
                    self._send(200, {"status": "stage_completed", "result": result})
                    return
                effect_id = intent.get("effect_id")
                execution_token = intent.get("execution_token")
                if not isinstance(effect_id, str) or not effect_id or not isinstance(execution_token, str) or not execution_token:
                    raise RuntimeError("Gateway stage-effect ownership was not returned.")
                try:
                    result = stage_executor(
                        scope=authorized.scope, artifacts=authorized.artifacts, payload=payload,
                    )
                    if not isinstance(result, dict):
                        raise TypeError("Stage executor must return a JSON object.")
                    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
                    if len(encoded) > max_body_bytes:
                        raise ValueError("stage_result_too_large")
                    stage_effect_ledger.complete(
                        effect_id=effect_id, execution_token=execution_token,
                        job_id=authorized.scope.job_id, worker_id=authorized.scope.worker_id,
                        operation="gazette.route.reconstruct.gateway", result=result,
                    )
                except Exception:
                    # The handler may already have persisted Artifacts or Runs.
                    # Never repeat it automatically if completion is ambiguous.
                    try:
                        stage_effect_ledger.require_reconciliation(
                            effect_id=effect_id,
                            execution_token=execution_token,
                            job_id=authorized.scope.job_id,
                            worker_id=authorized.scope.worker_id,
                            operation="gazette.route.reconstruct.gateway",
                            reason="gateway_stage_outcome_uncertain",
                        )
                    except Exception:
                        pass
                    raise
                self._send(200, {"status": "stage_completed", "result": result})
            except StageEffectConflict:
                self._send(409, {"error": {"code": "stage_idempotency_conflict"}})
            except StageEffectInProgress:
                self._send(409, {"error": {"code": "stage_execution_in_progress"}})
            except StageEffectReconciliationRequired:
                self._send(409, {"error": {"code": "stage_reconciliation_required"}})
            except AuthenticationError:
                self._send(401, {"error": {"code": "invalid_worker_credential"}})
            except FileNotFoundError:
                self._send(404, {"error": {"code": "active_job_claim_not_found"}})
            except AuthorizationError:
                self._send(403, {"error": {"code": "worker_stage_forbidden"}})
            except (TypeError, ValueError):
                self._send(400, {"error": {"code": "invalid_stage_request"}})
            except Exception:
                self._send(500, {"error": {"code": "worker_stage_failed"}})

        def do_GET(self) -> None:
            self._send(405, {"error": {"code": "method_not_allowed"}})

        def do_PUT(self) -> None:
            self._send(405, {"error": {"code": "method_not_allowed"}})

        def do_DELETE(self) -> None:
            self._send(405, {"error": {"code": "method_not_allowed"}})

    return ThreadingHTTPServer((host, port), Handler)
