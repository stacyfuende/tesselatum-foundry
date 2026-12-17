"""Tenant-scoped HTTP boundary for durable Foundry Jobs.

Mount this handler behind a trusted application gateway. The injected
PrincipalResolver must validate issuer, audience, expiry and project membership;
this module never interprets browser-supplied tenant or project identifiers.
"""
from __future__ import annotations

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from tessellatum_foundry.api.identity import (
    AuthenticationError,
    AuthorizationError,
    PrincipalResolver,
    reject_untrusted_scope,
    resolve_principal,
)
from tessellatum_foundry.api.reviewer_assertion import ReviewerAssertionSigner
from tessellatum_foundry.api.reconciliation_assertion import ReconciliationAssertionSigner
from tessellatum_foundry.execution.jobs import JobStateError, PostgresJobRepository
from tessellatum_foundry.execution.stage_effect_reconciliation import (
    StageEffectReconciliationEvidenceVerifier,
    resolve_stage_effect_reconciliation,
)
from tessellatum_foundry.execution.gazette_review_resume import (
    GazetteReviewArtifactVerifier,
    resume_gazette_review_job,
)
from tessellatum_foundry.execution.gazette_stage_handlers import (
    validate_gazette_route_job_request,
)

_MAX_BODY_BYTES = 256 * 1024
_JOB_ID = re.compile(r"^[A-Za-z0-9._:-]{1,255}$")


def create_jobs_server(
    *,
    principal_resolver: PrincipalResolver,
    repository: PostgresJobRepository,
    host: str = "127.0.0.1",
    port: int = 8081,
    max_concurrency: int = 8,
    artifact_verifier: GazetteReviewArtifactVerifier | None = None,
    reviewer_assertion_signer: ReviewerAssertionSigner | None = None,
    stage_effect_repository: Any | None = None,
    reconciliation_evidence_verifier: StageEffectReconciliationEvidenceVerifier | None = None,
    reconciliation_assertion_signer: ReconciliationAssertionSigner | None = None,
) -> ThreadingHTTPServer:
    """Create an independently mountable Jobs API with injected trust and storage."""
    if principal_resolver is None or repository is None:
        raise ValueError("A trusted principal resolver and Job repository are required.")
    if (
        not isinstance(max_concurrency, int)
        or isinstance(max_concurrency, bool)
        or not 1 <= max_concurrency <= 64
    ):
        raise ValueError("max_concurrency must be an integer between 1 and 64.")

    class Handler(BaseHTTPRequestHandler):
        server_version = "FoundryJobsAPI/1.0"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _principal(self, action: str):
            return resolve_principal(
                principal_resolver, self.headers.get("Authorization"), action=action
            )

        def _body(self) -> dict[str, Any]:
            raw_length = self.headers.get("Content-Length")
            if raw_length is None or not raw_length.isdigit():
                raise ValueError("A valid Content-Length header is required.")
            length = int(raw_length)
            if length < 1 or length > _MAX_BODY_BYTES:
                raise ValueError("Request body must be between 1 byte and 256 KiB.")
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("Request body was incomplete.")
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Request body must be a JSON object.")
            return payload

        def do_POST(self) -> None:
            path = urlsplit(self.path).path
            reconciliation_match = re.fullmatch(r"/v1/stage-effects/([^/]+)/reconciliation", path)
            if reconciliation_match:
                try:
                    self._principal("gazette.reconciliation.resolve")
                    if stage_effect_repository is None or reconciliation_evidence_verifier is None:
                        self._json(503, {"error": {"code": "reconciliation_verifier_unavailable"}})
                        return
                    if reconciliation_assertion_signer is None:
                        self._json(503, {"error": {"code": "reconciliation_signer_unavailable"}})
                        return
                    effect_id = unquote(reconciliation_match.group(1))
                    if not _JOB_ID.fullmatch(effect_id):
                        self._json(400, {"error": {"code": "invalid_effect_id"}})
                        return
                    payload = self._body()
                    if set(payload) != {"evidence"}:
                        raise ValueError("Supply exactly the evidence Artifact reference.")
                    result = resolve_stage_effect_reconciliation(
                        stage_effect_repository,
                        principal_resolver,
                        reconciliation_evidence_verifier,
                        reconciliation_assertion_signer,
                        authorization=self.headers.get("Authorization"),
                        payload={"effect_id": effect_id, **payload},
                    )
                    self._json(200, {"stage_effect": result})
                except AuthenticationError as error:
                    self._json(401, {"error": {"code": "unauthorized", "message": str(error)}})
                except AuthorizationError as error:
                    self._json(403, {"error": {"code": "forbidden", "message": str(error)}})
                except (ValueError, TypeError, KeyError) as error:
                    self._json(422, {"error": {"code": "reconciliation_rejected", "message": str(error)}})
                except Exception:
                    self._json(500, {"error": {"code": "internal_error", "message": "Foundry could not reconcile the stage effect."}})
                return
            review_match = re.fullmatch(r"/v1/jobs/([^/]+)/review", path)
            if review_match:
                try:
                    # Authenticate and authorize before revealing whether the
                    # review-verification dependency is configured.
                    self._principal("gazette.review.submit")
                    if artifact_verifier is None:
                        self._json(503, {"error": {"code": "review_verifier_unavailable"}})
                        return
                    if reviewer_assertion_signer is None:
                        self._json(503, {"error": {"code": "review_signer_unavailable"}})
                        return
                    job_id = unquote(review_match.group(1))
                    if not _JOB_ID.fullmatch(job_id):
                        self._json(400, {"error": {"code": "invalid_job_id"}})
                        return
                    payload = self._body()
                    if set(payload) != {"queue_artifact", "decision_artifact"}:
                        raise ValueError("Supply exactly queue_artifact and decision_artifact.")
                    result = resume_gazette_review_job(
                        repository,
                        principal_resolver,
                        artifact_verifier,
                        authorization=self.headers.get("Authorization"),
                        payload={"job_id": job_id, **payload},
                        assertion_signer=reviewer_assertion_signer,
                    )
                    self._json(200, {"job": result})
                except AuthenticationError as error:
                    self._json(401, {"error": {"code": "unauthorized", "message": str(error)}})
                except AuthorizationError as error:
                    self._json(403, {"error": {"code": "forbidden", "message": str(error)}})
                except FileNotFoundError:
                    self._json(404, {"error": {"code": "job_not_found"}})
                except JobStateError as error:
                    self._json(409, {"error": {"code": "job_conflict", "message": str(error)}})
                except (ValueError, TypeError, KeyError) as error:
                    self._json(422, {"error": {"code": "review_rejected", "message": str(error)}})
                except Exception:
                    self._json(500, {"error": {"code": "internal_error", "message": "Foundry could not resume the review Job."}})
                return
            if path != "/v1/jobs":
                self._json(404, {"error": {"code": "not_found"}})
                return
            try:
                principal = self._principal("jobs:create")
                payload = self._body()
                reject_untrusted_scope(payload, principal)
                if set(payload) != {"operation", "request"}:
                    raise ValueError("Supply exactly operation and request.")
                operation = payload["operation"]
                request = payload["request"]
                if not isinstance(operation, str) or not operation.strip():
                    raise ValueError("operation must be a non-empty string.")
                if not isinstance(request, dict):
                    raise ValueError("request must be a JSON object.")
                if operation == "gazette.route.reconstruct":
                    # Fail before persistence when source text or stop geometry
                    # is incomplete. This preflight makes no provider calls.
                    validate_gazette_route_job_request(request)
                idempotency_key = self.headers.get("Idempotency-Key", "")
                if not idempotency_key or len(idempotency_key) > 255:
                    raise ValueError("A 1–255 character Idempotency-Key header is required.")
                create_authenticated = getattr(repository, "create_authenticated", None)
                if create_authenticated is None:
                    raise RuntimeError("Jobs repository lacks the database-authenticated application create capability.")
                job, created = create_authenticated(
                    tenant_id=principal.tenant_id,
                    project_id=principal.project_id,
                    operation=operation,
                    idempotency_key=idempotency_key,
                    request=request,
                )
                self._json(201 if created else 200, {"job": job, "created": created})
            except AuthenticationError as error:
                self._json(401, {"error": {"code": "unauthorized", "message": str(error)}})
            except AuthorizationError as error:
                self._json(403, {"error": {"code": "forbidden", "message": str(error)}})
            except JobStateError as error:
                self._json(409, {"error": {"code": "job_conflict", "message": str(error)}})
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
                self._json(400, {"error": {"code": "invalid_request", "message": str(error)}})
            except Exception:
                self._json(500, {"error": {"code": "internal_error", "message": "Foundry could not create the Job."}})

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            path = parsed.path
            if path == "/v1/jobs":
                try:
                    principal = self._principal("jobs:read")
                    query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                    if set(query) - {"limit"} or any(len(values) != 1 for values in query.values()):
                        raise ValueError("Only one optional limit query parameter is supported.")
                    raw_limit = query.get("limit", ["50"])[0]
                    if not raw_limit.isdecimal() or not 1 <= int(raw_limit) <= 100:
                        raise ValueError("limit must be an integer between 1 and 100.")
                    limit = int(raw_limit)
                    jobs = repository.list_recent(tenant_id=principal.tenant_id, project_id=principal.project_id, limit=limit)
                    self._json(200, {"jobs": jobs, "limit": limit})
                except AuthenticationError as error:
                    self._json(401, {"error": {"code": "unauthorized", "message": str(error)}})
                except AuthorizationError as error:
                    self._json(403, {"error": {"code": "forbidden", "message": str(error)}})
                except (ValueError, TypeError) as error:
                    self._json(400, {"error": {"code": "invalid_request", "message": str(error)}})
                except Exception:
                    self._json(500, {"error": {"code": "internal_error", "message": "Foundry could not list Jobs."}})
                return
            parts = path.split("/")
            if len(parts) not in (4, 5) or parts[:3] != ["", "v1", "jobs"]:
                self._json(404, {"error": {"code": "not_found"}})
                return
            try:
                principal = self._principal("jobs:read")
                job_id = unquote(parts[3])
                if not _JOB_ID.fullmatch(job_id):
                    self._json(400, {"error": {"code": "invalid_job_id"}})
                    return
                job = repository.get(
                    tenant_id=principal.tenant_id,
                    project_id=principal.project_id,
                    job_id=job_id,
                )
                if len(parts) == 5:
                    if parts[4] != "events":
                        self._json(404, {"error": {"code": "not_found"}})
                        return
                    events = repository.list_events(
                        tenant_id=principal.tenant_id,
                        project_id=principal.project_id,
                        job_id=job_id,
                    )
                    self._json(200, {"job_id": job_id, "events": events})
                    return
                self._json(200, {"job": job})
            except AuthenticationError as error:
                self._json(401, {"error": {"code": "unauthorized", "message": str(error)}})
            except AuthorizationError as error:
                self._json(403, {"error": {"code": "forbidden", "message": str(error)}})
            except FileNotFoundError:
                # Do not disclose whether a Job exists in another tenant/project.
                self._json(404, {"error": {"code": "job_not_found"}})
            except Exception:
                self._json(500, {"error": {"code": "internal_error", "message": "Foundry could not retrieve the Job."}})

    class BoundedServer(ThreadingHTTPServer):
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
