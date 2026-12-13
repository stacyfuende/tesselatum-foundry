"""Authenticated, tenant-scoped Gazette review decision submission API.

A decision is applied to one exact immutable queue snapshot and persisted as a
new immutable Artifact. Reviewer identity is derived only from the verified
principal; browser-supplied tenant, project, reviewer, or timestamp is ignored.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from tessellatum_foundry.api.identity import (
    AuthenticationError,
    AuthorizationError,
    PrincipalResolver,
    resolve_principal,
)
from tessellatum_foundry.planning.place_review import record_place_candidate_decision
from tessellatum_foundry.planning.route_review import record_candidate_decision

_MAX_BODY = 64 * 1024
_ID = re.compile(r"^[A-Za-z0-9._:-]{1,255}$")
_VERSION = re.compile(r"^[A-Za-z0-9.+_-]{1,128}$")
_JSON = "application/json"


def submit_gazette_review_decision(
    *, principal: Any, artifact_catalog: Any, payload: dict[str, Any]
) -> dict[str, Any]:
    """Validate, apply and immutably persist one decision against an exact queue."""
    expected_fields = {
        "queue_artifact", "decision_artifact_id", "decision_artifact_version",
        "review_type", "entry_id", "source_id", "decision", "rationale",
    }
    optional_fields = {"max_snap_distance_m", "previous_decision_artifact"}
    if set(payload) - (expected_fields | optional_fields):
        raise ValueError("Request contains unsupported fields.")
    if set(payload) - optional_fields != expected_fields:
        raise ValueError("Request is missing required review decision fields.")

    queue_ref = payload["queue_artifact"]
    if not isinstance(queue_ref, dict) or set(queue_ref) != {"artifact_id", "version", "checksum"}:
        raise ValueError("queue_artifact must contain artifact_id, version and checksum.")
    if not all(isinstance(queue_ref[k], str) and queue_ref[k].strip() for k in queue_ref):
        raise ValueError("queue_artifact fields must be non-empty strings.")
    artifact_id, version = payload["decision_artifact_id"], payload["decision_artifact_version"]
    if not isinstance(artifact_id, str) or not _ID.fullmatch(artifact_id):
        raise ValueError("decision_artifact_id is invalid.")
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise ValueError("decision_artifact_version is invalid.")
    review_type = payload["review_type"]
    if review_type not in {"road", "place"}:
        raise ValueError("review_type must be road or place.")
    role = "gazette_route_review_queue" if review_type == "road" else "gazette_place_review_queue"

    record = artifact_catalog.get(
        tenant_id=principal.tenant_id, project_id=principal.project_id,
        artifact_id=queue_ref["artifact_id"], version=queue_ref["version"],
    )
    scope = record.get("scope") if isinstance(record, dict) else None
    if scope != {"tenant_id": principal.tenant_id, "project_id": principal.project_id}:
        raise ValueError("Queue Artifact catalog returned a record outside the authorized scope.")
    artifact = record.get("artifact") if isinstance(record, dict) else None
    if not isinstance(artifact, dict):
        raise ValueError("Queue Artifact catalog record is malformed.")
    if artifact.get("media_type") != _JSON:
        raise ValueError("Review queue must be application/json.")
    checksum = artifact.get("checksum", {})
    if checksum.get("algorithm") != "sha256" or checksum.get("value") != queue_ref["checksum"]:
        raise ValueError("Queue Artifact checksum does not match the submitted reference.")
    metadata = artifact.get("metadata") or {}
    if metadata.get("artifact_role") != role:
        raise ValueError("Queue Artifact has an unexpected review role.")
    parent = {
        "artifact_id": queue_ref["artifact_id"],
        "version": queue_ref["version"],
        "checksum": queue_ref["checksum"],
    }
    state_ref = payload.get("previous_decision_artifact")
    if state_ref is None:
        state_artifact_id, state_version = queue_ref["artifact_id"], queue_ref["version"]
    else:
        if not isinstance(state_ref, dict) or set(state_ref) != {"artifact_id", "version", "checksum"}:
            raise ValueError("previous_decision_artifact must contain artifact_id, version and checksum.")
        if not all(isinstance(state_ref[k], str) and state_ref[k].strip() for k in state_ref):
            raise ValueError("previous_decision_artifact fields must be non-empty strings.")
        state_record = artifact_catalog.get(
            tenant_id=principal.tenant_id, project_id=principal.project_id,
            artifact_id=state_ref["artifact_id"], version=state_ref["version"],
        )
        state_scope = state_record.get("scope") if isinstance(state_record, dict) else None
        state_artifact = state_record.get("artifact") if isinstance(state_record, dict) else None
        if state_scope != {"tenant_id": principal.tenant_id, "project_id": principal.project_id} or not isinstance(state_artifact, dict):
            raise ValueError("Previous decision Artifact is outside the authorized scope or malformed.")
        state_checksum = state_artifact.get("checksum", {})
        state_metadata = state_artifact.get("metadata") or {}
        if state_checksum.get("algorithm") != "sha256" or state_checksum.get("value") != state_ref["checksum"]:
            raise ValueError("Previous decision Artifact checksum does not match.")
        if state_artifact.get("media_type") != _JSON or state_metadata.get("artifact_role") != role:
            raise ValueError("Previous decision Artifact has an unexpected role or media type.")
        if state_metadata.get("parent_queue_artifact") != parent:
            raise ValueError("Previous decision Artifact belongs to a different queue snapshot.")
        state_artifact_id, state_version = state_ref["artifact_id"], state_ref["version"]

    reviewer = principal.issuer + "|" + principal.subject
    request_fingerprint = hashlib.sha256(
        json.dumps(
            {"principal": reviewer, "payload": payload},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    # A client may lose the response after the immutable write succeeds. A retry
    # with the same artifact reference and identical request must return that
    # existing result rather than attempting a conflicting second write.
    try:
        existing = artifact_catalog.get(
            tenant_id=principal.tenant_id, project_id=principal.project_id,
            artifact_id=artifact_id, version=version,
        )
    except FileNotFoundError:
        existing = None
    if existing is not None:
        existing_scope = existing.get("scope") if isinstance(existing, dict) else None
        existing_artifact = existing.get("artifact") if isinstance(existing, dict) else None
        existing_metadata = existing_artifact.get("metadata") if isinstance(existing_artifact, dict) else None
        existing_checksum = existing_artifact.get("checksum", {}) if isinstance(existing_artifact, dict) else {}
        if (
            existing_scope != {"tenant_id": principal.tenant_id, "project_id": principal.project_id}
            or not isinstance(existing_artifact, dict)
            or not isinstance(existing_metadata, dict)
            or existing_artifact.get("media_type") != _JSON
            or existing_metadata.get("artifact_role") != role
            or existing_metadata.get("parent_queue_artifact") != parent
            or existing_metadata.get("previous_decision_artifact") != state_ref
            or existing_metadata.get("decision_request_fingerprint") != request_fingerprint
            or existing_checksum.get("algorithm") != "sha256"
        ):
            raise ValueError("Decision Artifact reference already exists for a different request or lineage.")
        return {
            "decision_artifact": {
                "artifact_id": artifact_id, "version": version,
                "checksum": existing_checksum["value"],
            },
            "queue_artifact": parent,
            "previous_decision_artifact": state_ref,
            "review_type": review_type,
            "replayed": True,
        }

    raw = artifact_catalog.read_bytes(
        tenant_id=principal.tenant_id, project_id=principal.project_id,
        artifact_id=state_artifact_id, version=state_version,
    )
    if not isinstance(raw, bytes):
        raise ValueError("Review Artifact content is invalid.")
    queue = json.loads(raw.decode("utf-8"))
    expected_workflow = (
        "gazette-route-reconstruction-review" if review_type == "road"
        else "gazette-place-identity-review"
    )
    if not isinstance(queue, dict) or queue.get("workflow") != expected_workflow:
        raise ValueError("Queue content does not match the requested review type.")

    reviewed_at = datetime.now(UTC).isoformat()
    common = {
        "source_id": payload["source_id"],
        "decision": payload["decision"],
        "reviewer": reviewer,
        "reviewed_at": reviewed_at,
        "rationale": payload["rationale"],
    }
    if review_type == "road":
        if "max_snap_distance_m" in payload:
            raise ValueError("max_snap_distance_m is only valid for place review.")
        updated = record_candidate_decision(
            queue, instruction_id=payload["entry_id"], **common
        )
    else:
        updated = record_place_candidate_decision(
            queue, entry_id=payload["entry_id"],
            max_snap_distance_m=payload.get("max_snap_distance_m", 50.0),
            **common,
        )

    encoded = json.dumps(
        updated, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    saved = artifact_catalog.put(
        tenant_id=principal.tenant_id,
        project_id=principal.project_id,
        artifact_id=artifact_id,
        version=version,
        content=encoded,
        created_by=reviewer,
        media_type=_JSON,
        format_name="foundry-gazette-review-queue+json",
        metadata={
            "artifact_role": role,
            "parent_queue_artifact": parent,
            "review_type": review_type,
            "reviewer_subject": reviewer,
            "previous_decision_artifact": state_ref,
            "decision_request_fingerprint": request_fingerprint,
        },
    )
    saved_artifact = saved.get("artifact") if isinstance(saved, dict) else None
    if not isinstance(saved_artifact, dict):
        raise RuntimeError("Artifact catalog returned an invalid decision Artifact.")
    return {
        "decision_artifact": {
            "artifact_id": saved_artifact["artifact_id"],
            "version": saved_artifact["version"],
            "checksum": saved_artifact["checksum"]["value"],
        },
        "queue_artifact": parent,
        "previous_decision_artifact": state_ref,
        "review_type": review_type,
        "replayed": False,
    }


def create_review_decisions_server(
    *, principal_resolver: PrincipalResolver, artifact_catalog: Any,
    host: str = "127.0.0.1", port: int = 8083, max_concurrency: int = 8,
) -> ThreadingHTTPServer:
    """Create the authenticated review-decision HTTP boundary."""
    if principal_resolver is None or not callable(getattr(principal_resolver, "resolve", None)):
        raise ValueError("A trusted PrincipalResolver is required.")
    if not all(callable(getattr(artifact_catalog, name, None)) for name in ("get", "read_bytes", "put")):
        raise ValueError("A tenant-scoped immutable Artifact catalog is required.")
    if not isinstance(max_concurrency, int) or isinstance(max_concurrency, bool) or not 1 <= max_concurrency <= 64:
        raise ValueError("max_concurrency must be between 1 and 64.")

    class Handler(BaseHTTPRequestHandler):
        server_version = "FoundryGazetteReviewAPI/1.0"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _json(self, status: int, body: dict[str, Any]) -> None:
            encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(encoded)

        def do_POST(self) -> None:
            if urlsplit(self.path).path != "/v1/reviews/decisions":
                self._json(404, {"error": {"code": "not_found"}})
                return
            try:
                principal = resolve_principal(
                    principal_resolver, self.headers.get("Authorization"),
                    action="gazette.review.submit",
                )
                raw_length = self.headers.get("Content-Length", "")
                if not raw_length.isdecimal() or not 1 <= int(raw_length) <= _MAX_BODY:
                    raise ValueError("Request body must be between 1 byte and 64 KiB.")
                raw = self.rfile.read(int(raw_length))
                if len(raw) != int(raw_length):
                    raise ValueError("Request body was incomplete.")
                payload = json.loads(raw.decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("Request body must be a JSON object.")
                result = submit_gazette_review_decision(
                    principal=principal, artifact_catalog=artifact_catalog, payload=payload
                )
                self._json(201, result)
            except AuthenticationError as error:
                self._json(401, {"error": {"code": "unauthorized", "message": str(error)}})
            except AuthorizationError as error:
                self._json(403, {"error": {"code": "forbidden", "message": str(error)}})
            except FileNotFoundError:
                self._json(404, {"error": {"code": "queue_artifact_not_found"}})
            except (ValueError, TypeError, KeyError, UnicodeDecodeError, json.JSONDecodeError) as error:
                self._json(422, {"error": {"code": "review_rejected", "message": str(error)}})
            except Exception:
                self._json(500, {"error": {"code": "internal_error"}})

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
                    request.sendall(b"HTTP/1.1 503 Service Unavailable\\r\\nConnection: close\\r\\nRetry-After: 2\\r\\nContent-Length: 0\\r\\n\\r\\n")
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
