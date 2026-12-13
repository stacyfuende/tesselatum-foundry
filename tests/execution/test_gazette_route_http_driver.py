from __future__ import annotations

from tessellatum_foundry.execution.gazette_route_operation import GazetteRouteOperation
from tessellatum_foundry.execution.gazette_route_http_driver import HttpGazetteRouteStageDriver, GazetteRouteServiceError


class FakeClient:
    def __init__(self):
        self.calls = []

    def post(self, path, payload):
        self.calls.append(("POST", path, payload))
        if path.endswith("source-backed"):
            return {
                "status": "route_and_source_acquired", "run_id": "run-1",
                "source_acquisition": {"status": "acquired_not_network_approved",
                    "acquisition": {"acquisition_id": "osm-1"},
                    "artifacts": {
                        "roads": {"artifact_id": "roads", "version": "1.0.0", "checksum": {"value": "r"}},
                        "restrictions": {"artifact_id": "restrictions", "version": "1.0.0", "checksum": {"value": "t"}},
                    }},
                "gazette_review": {"directions": [{
                    "queue": {"direction": "outbound"},
                    "artifact": {"artifact_id": "road-queue", "version": "1.0.0", "checksum": {"value": "q"}},
                }]},
            }
        if path.endswith("places/reviews/create"):
            return {"artifact": {"artifact_id": "place-queue", "version": "1.0.0", "checksum": {"value": "p"}}}
        if path.endswith("reviews/reconstruct"):
            return {
                "route_approval_status": "not_approved", "status": "candidate",
                "candidate_geometry_artifact": {"artifact_id": "candidate", "version": "1.0.0", "checksum": {"value": "c"}},
                "reconstruction_report_artifact": {"artifact_id": "report", "version": "1.0.0", "checksum": {"value": "x"}},
            }
        return {"status": "passed"}

    def get(self, path):
        self.calls.append(("GET", path))
        return {"report": {"route_approval_status": "not_approved"}}


class Context:
    def heartbeat(self):
        pass


def request():
    return {
        "route_id": "GN16879-01", "direction": "outbound",
        "parsed_route": {"route": {"route_id": "GN16879-01"},
            "directions": [{"direction": "outbound", "instructions": []},
                           {"direction": "return", "instructions": []}]},
        "stops": {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [36.8, -1.2]}, "properties": {}}]},
        "gazetteer_artifact": {"artifact_id": "gazetteer", "version": "1.0.0"},
    }


def test_concrete_driver_acquires_only_requested_direction_queue_and_artifact_lineage():
    client = FakeClient()
    driver = HttpGazetteRouteStageDriver(client)
    result = driver.execute(stage="source_acquisition", request=request(), checkpoint={}, context=Context())
    assert result.checkpoint_updates["road_review_queue"]["artifact_id"] == "road-queue"
    assert result.checkpoint_updates["network_artifacts"]["roads"]["checksum"] == "r"
    assert result.run_ids == ("run-1",)
    sent = client.calls[0][2]["parsed_route"]
    assert [item["direction"] for item in sent["directions"]] == ["outbound"]


def test_concrete_driver_pauses_for_road_review_and_place_review():
    client = FakeClient()
    driver = HttpGazetteRouteStageDriver(client)
    road = driver.execute(stage="road_review", request=request(),
        checkpoint={"road_review_queue": {"artifact_id": "q", "version": "1.0.0", "checksum": "q"}},
        context=Context())
    assert road.outcome == "waiting_for_review"
    place = driver.execute(stage="place_review", request=request(),
        checkpoint={"gazetteer_artifact": request()["gazetteer_artifact"]}, context=Context())
    assert place.outcome == "waiting_for_review"
    assert place.checkpoint_updates["place_review_queue"]["artifact_id"] == "place-queue"


def test_concrete_driver_reconstructs_validates_and_retrieves_report_without_approving():
    client = FakeClient()
    driver = HttpGazetteRouteStageDriver(client)
    checkpoint = {
        "road_review_decision": {"artifact_id": "rd", "version": "1.0.0", "checksum": "rd"},
        "place_review_decision": {"artifact_id": "pd", "version": "1.0.0", "checksum": "pd"},
        "network_artifacts": {
            "roads": {"artifact_id": "roads", "version": "1.0.0", "checksum": "r"},
            "restrictions": {"artifact_id": "restrictions", "version": "1.0.0", "checksum": "t"},
        },
    }
    reconstructed = driver.execute(stage="reconstruction", request=request(), checkpoint=checkpoint, context=Context())
    checkpoint.update(reconstructed.checkpoint_updates)
    assert checkpoint["route_approval_status"] == "not_approved"
    validated = driver.execute(stage="validation", request=request(), checkpoint=checkpoint, context=Context())
    checkpoint.update(validated.checkpoint_updates)
    report = driver.execute(stage="report", request=request(), checkpoint=checkpoint, context=Context())
    assert report.outcome == "succeeded"
    assert report.checkpoint_updates["route_approval_status"] == "not_approved"


def test_driver_rejects_mismatched_or_missing_route_inputs():
    client = FakeClient()
    driver = HttpGazetteRouteStageDriver(client)
    bad = request()
    bad["parsed_route"]["route"]["route_id"] = "other"
    try:
        driver.execute(stage="route_candidate", request=bad, checkpoint={}, context=Context())
    except GazetteRouteServiceError:
        pass
    else:
        raise AssertionError("mismatched route identity must fail closed")
