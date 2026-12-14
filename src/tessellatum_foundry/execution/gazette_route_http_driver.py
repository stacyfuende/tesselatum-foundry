"""Concrete HTTP adapter for the durable Gazette route Job workflow.

The worker talks only to the authenticated Foundry route service. It does not
reimplement GIS operations or fabricate route geometry; immutable Artifacts
remain the hand-off between workflow stages.
"""
from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from tessellatum_foundry.execution.gazette_route_operation import GazetteStageResult


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # The worker credential must never be forwarded to a redirect host.
        return None


def _open_no_redirect(request: Request, timeout: float):
    return build_opener(_NoRedirectHandler()).open(request, timeout=timeout)


class GazetteRouteServiceError(RuntimeError):
    """A bounded request to the Foundry route service failed."""


class FoundryRouteApiClient:
    """Small stdlib HTTP client; credentials stay in the worker process."""

    def __init__(
        self, base_url: str, token: str, *, timeout: float = 45.0,
        allow_loopback_http: bool = False,
    ) -> None:
        parsed = urlsplit(base_url) if isinstance(base_url, str) else None
        secure_https = parsed is not None and parsed.scheme == "https" and bool(parsed.hostname)
        loopback_http = (
            allow_loopback_http
            and parsed is not None
            and parsed.scheme == "http"
            and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
        )
        if (
            parsed is None or not (secure_https or loopback_http)
            or parsed.username or parsed.password or parsed.query or parsed.fragment
        ):
            raise ValueError("Foundry API URL must use HTTPS; HTTP is permitted only for explicit loopback use.")
        if not isinstance(token, str) or len(token) < 32:
            raise ValueError("Foundry route API token must contain at least 32 characters.")
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not 1 <= timeout <= 180:
            raise ValueError("timeout must be between 1 and 180 seconds.")
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.timeout = float(timeout)

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", path, payload)

    def get(self, path: str) -> dict[str, Any]:
        return self._request("GET", path)

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not path.startswith("/v1/") or ".." in path.split("/"):
            raise ValueError("Only Foundry v1 API paths are permitted.")
        body = None if payload is None else json.dumps(
            payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
        request = Request(
            self.base_url + path,
            data=body,
            method=method,
            headers={
                "Authorization": "Bearer " + self._token,
                "Accept": "application/json",
                **({"Content-Type": "application/json"} if body is not None else {}),
            },
        )
        try:
            with _open_no_redirect(request, timeout=self.timeout) as response:
                document = json.loads(response.read(8 * 1024 * 1024 + 1).decode("utf-8"))
        except HTTPError as error:
            # Never propagate response headers or credentials into Job events.
            raise GazetteRouteServiceError(f"Foundry route API returned HTTP {error.code}.") from None
        except (URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise GazetteRouteServiceError(
                f"Foundry route API request failed ({type(error).__name__})."
            ) from None
        if not isinstance(document, dict):
            raise GazetteRouteServiceError("Foundry route API returned a non-object response.")
        return document


def _artifact_ref(record: Any, label: str) -> dict[str, str]:
    if not isinstance(record, dict):
        raise GazetteRouteServiceError(f"{label} Artifact record is missing.")
    checksum = record.get("checksum")
    if not isinstance(checksum, dict):
        raise GazetteRouteServiceError(f"{label} Artifact checksum is missing.")
    result = {
        "artifact_id": record.get("artifact_id"),
        "version": record.get("version"),
        "checksum": checksum.get("value"),
    }
    if not all(isinstance(value, str) and value.strip() for value in result.values()):
        raise GazetteRouteServiceError(f"{label} Artifact reference is incomplete.")
    return result


def _api_ref(reference: dict[str, str]) -> dict[str, str]:
    return {"artifact_id": reference["artifact_id"], "version": reference["version"]}


class HttpGazetteRouteStageDriver:
    """Execute each Gazette stage through the existing authenticated API."""

    def __init__(self, client: FoundryRouteApiClient) -> None:
        self.client = client

    @staticmethod
    def _scoped_request(request: dict[str, Any]) -> dict[str, Any]:
        parsed = request.get("parsed_route")
        if not isinstance(parsed, dict) or not isinstance(parsed.get("route"), dict):
            raise GazetteRouteServiceError("Job requires a parsed_route object.")
        route_id, direction = request.get("route_id"), request.get("direction")
        if parsed["route"].get("route_id") != route_id:
            raise GazetteRouteServiceError("parsed_route route_id does not match the Job.")
        directions = parsed.get("directions")
        if not isinstance(directions, list):
            raise GazetteRouteServiceError("parsed_route directions must be a list.")
        selected = [item for item in directions if isinstance(item, dict) and item.get("direction") == direction]
        if len(selected) != 1:
            raise GazetteRouteServiceError("parsed_route must contain exactly one requested direction.")
        return {key: value for key, value in parsed.items() if key != "directions"} | {"directions": selected}

    def execute(self, *, stage: str, request: dict[str, Any], checkpoint: dict[str, Any], context: Any) -> GazetteStageResult:
        context.heartbeat()
        parsed = self._scoped_request(request)
        if stage == "route_candidate":
            stops = request.get("stops")
            if not isinstance(stops, dict) or stops.get("type") != "FeatureCollection" or not isinstance(stops.get("features"), list) or not stops["features"]:
                raise GazetteRouteServiceError("Job requires a non-empty Point stops FeatureCollection.")
            gazetteer = request.get("gazetteer_artifact")
            if not isinstance(gazetteer, dict) or not all(
                isinstance(gazetteer.get(key), str) and gazetteer[key].strip()
                for key in ("artifact_id", "version")
            ):
                raise GazetteRouteServiceError("Job requires a gazetteer_artifact reference.")
            return GazetteStageResult(
                outcome="continue",
                checkpoint_updates={"parsed_route": parsed, "gazetteer_artifact": gazetteer},
                detail={"stage": "route_inputs_validated"},
            )

        if stage == "source_acquisition":
            payload = {"stops": request["stops"], "parsed_route": parsed}
            for key in ("travel_profile", "objective", "round_trip", "max_route_distance_m", "max_route_duration_s"):
                if key in request:
                    payload[key] = request[key]
            result = self.client.post("/v1/network/routes/source-backed", payload)
            if result.get("status") != "route_and_source_acquired":
                raise GazetteRouteServiceError("Route candidate or bounded OSM source acquisition did not complete.")
            acquisition = result.get("source_acquisition", {}).get("artifacts", {})
            roads = _artifact_ref(acquisition.get("roads"), "OSM roads")
            restrictions = _artifact_ref(acquisition.get("restrictions"), "OSM restrictions")
            review = result.get("gazette_review", {})
            directions = review.get("directions", []) if isinstance(review, dict) else []
            direction = request["direction"]
            queues = [
                item for item in directions
                if isinstance(item, dict) and isinstance(item.get("queue"), dict)
                and item["queue"].get("direction") == direction
            ]
            if len(queues) != 1:
                raise GazetteRouteServiceError("Source acquisition did not return one review queue for the requested direction.")
            queue = _artifact_ref(queues[0].get("artifact"), "Road review queue")
            return GazetteStageResult(
                outcome="continue",
                checkpoint_updates={
                    "network_artifacts": {"roads": roads, "restrictions": restrictions},
                    "road_review_queue": queue,
                    "route_run_id": result.get("run_id"),
                    "osm_acquisition_id": result.get("source_acquisition", {}).get("acquisition", {}).get("acquisition_id"),
                },
                artifact_refs=tuple(
                    {"artifact_id": ref["artifact_id"], "version": ref["version"]}
                    for ref in (roads, restrictions, queue)
                ),
                run_ids=(result["run_id"],) if isinstance(result.get("run_id"), str) else (),
                detail={"source_status": result["source_acquisition"].get("status")},
            )

        if stage == "road_review":
            queue = checkpoint.get("road_review_queue")
            if not isinstance(queue, dict):
                raise GazetteRouteServiceError("Road review queue reference is missing.")
            return GazetteStageResult(
                outcome="waiting_for_review",
                checkpoint_updates={"road_review_queue": queue},
                artifact_refs=({"artifact_id": queue["artifact_id"], "version": queue["version"]},),
            )

        if stage == "place_review":
            gazetteer = checkpoint.get("gazetteer_artifact")
            if not isinstance(gazetteer, dict):
                raise GazetteRouteServiceError("Gazetteer Artifact reference is missing.")
            result = self.client.post("/v1/network/gazette/places/reviews/create", {
                "parsed_route": parsed, "gazetteer_artifact": gazetteer,
            })
            queue = _artifact_ref(result.get("artifact"), "Place review queue")
            return GazetteStageResult(
                outcome="waiting_for_review",
                checkpoint_updates={"place_review_queue": queue},
                artifact_refs=({"artifact_id": queue["artifact_id"], "version": queue["version"]},),
                detail={"readiness": result.get("readiness")},
            )

        if stage == "reconstruction":
            road_decision = checkpoint.get("road_review_decision")
            place_decision = checkpoint.get("place_review_decision")
            network = checkpoint.get("network_artifacts")
            if not all(isinstance(item, dict) for item in (road_decision, place_decision, network)):
                raise GazetteRouteServiceError("Both review decisions and source network Artifacts are required.")
            result = self.client.post("/v1/network/gazette/reviews/reconstruct", {
                "queue_artifact": _api_ref(road_decision),
                "network_artifacts": {
                    key: _api_ref(network[key]) for key in ("roads", "restrictions")
                },
                "place_review_artifact": _api_ref(place_decision),
            })
            candidate = _artifact_ref(result.get("candidate_geometry_artifact"), "Candidate geometry")
            report = _artifact_ref(result.get("reconstruction_report_artifact"), "Reconstruction report")
            if result.get("route_approval_status") != "not_approved":
                raise GazetteRouteServiceError("Reconstruction result did not preserve the not-approved route status.")
            return GazetteStageResult(
                outcome="continue",
                checkpoint_updates={"candidate_geometry": candidate, "reconstruction_report": report,
                                    "route_approval_status": "not_approved"},
                artifact_refs=tuple(
                    {"artifact_id": ref["artifact_id"], "version": ref["version"]}
                    for ref in (candidate, report)
                ),
                detail={"candidate_status": result.get("status")},
            )

        if stage == "validation":
            candidate = checkpoint.get("candidate_geometry")
            if not isinstance(candidate, dict):
                raise GazetteRouteServiceError("Candidate geometry Artifact is missing.")
            result = self.client.post("/v1/network/gazette/reviews/validate", {
                "candidate_artifact": _api_ref(candidate),
            })
            return GazetteStageResult(
                outcome="continue",
                checkpoint_updates={"validation_result": result},
                detail={"validation_status": result.get("status")},
            )

        if stage == "report":
            report = checkpoint.get("reconstruction_report")
            if not isinstance(report, dict):
                raise GazetteRouteServiceError("Reconstruction report Artifact is missing.")
            result = self.client.get(
                "/v1/network/gazette/reports/"
                + quote(report["artifact_id"], safe="")
                + "/" + quote(report["version"], safe="")
            )
            document = result.get("report", result)
            if not isinstance(document, dict) or document.get("route_approval_status") != "not_approved":
                raise GazetteRouteServiceError("Retrieved report is invalid or does not preserve not_approved status.")
            return GazetteStageResult(
                outcome="succeeded",
                checkpoint_updates={"route_approval_status": "not_approved", "report_verified": True},
                detail={"report_artifact": _api_ref(report)},
            )

        raise GazetteRouteServiceError(f"Unsupported Gazette stage: {stage}")
