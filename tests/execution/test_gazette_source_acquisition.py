from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from tessellatum_foundry.execution.gazette_source_acquisition import (
    create_gazette_source_acquisition_handler,
)


class FakeFoundry:
    def __init__(self):
        self.records = {}
        self.contents = {}
        self.network_route_runner = FakeRouteRunner(self)
        self.capabilities = SimpleNamespace(get=lambda *_: {
            "capability_id": "network.route", "version": "1.0.0",
        })

    def store_artifact(self, *, artifact_id, version, content, created_by,
                       media_type, format_name, spatial=None, rights=None, metadata=None):
        checksum = hashlib.sha256(content).hexdigest()
        record = {
            "artifact_id": artifact_id, "version": version,
            "checksum": {"algorithm": "sha256", "value": checksum},
            "created_by": created_by, "media_type": media_type,
            "format": format_name, "spatial": spatial, "rights": rights,
            "metadata": metadata or {},
        }
        key = (artifact_id, version)
        if key in self.records:
            assert self.records[key] == record
        self.records[key] = record
        self.contents[key] = content
        return record

    def get_artifact(self, artifact_id, version):
        return self.records[(artifact_id, version)]

    def read_artifact(self, record):
        return self.contents[(record["artifact_id"], record["version"])]


class FakeRouteRunner:
    def __init__(self, foundry):
        self.foundry = foundry
        self.calls = []

    def execute(self, *, cell, capability, actor_id):
        self.calls.append((cell, capability, actor_id))
        route = {
            "type": "FeatureCollection", "features": [],
        }
        legs = {"type": "FeatureCollection", "features": []}
        route_record = self.foundry.store_artifact(
            artifact_id="run.route", version="1.0.0",
            content=json.dumps(route).encode(), created_by=actor_id,
            media_type="application/vnd.tessellatum.spatial-feature-collection+json",
            format_name="geojson",
            spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                     "geometry_types": ["LineString"]},
            metadata={"provider_provenance": {"osm_way_ids": [101]}},
        )
        legs_record = self.foundry.store_artifact(
            artifact_id="run.legs", version="1.0.0",
            content=json.dumps(legs).encode(), created_by=actor_id,
            media_type="application/vnd.tessellatum.network-route-legs+json",
            format_name="json",
        )
        return SimpleNamespace(run={
            "run_id": "run-123", "status": "succeeded",
            "outputs": [
                {"output_port": "route", "artifact": {
                    "artifact_id": route_record["artifact_id"], "version": route_record["version"],
                }},
                {"output_port": "legs", "artifact": {
                    "artifact_id": legs_record["artifact_id"], "version": legs_record["version"],
                }},
            ],
        })


def _seed_stops(foundry):
    record = foundry.store_artifact(
        artifact_id="stops.input", version="1.0.0", content=json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": "stop-1", "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {}},
            {"type": "Feature", "id": "stop-2", "geometry": {"type": "Point", "coordinates": [36.9, -1.2]}, "properties": {}},
        ]}).encode(),
        created_by="worker-a",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        format_name="geojson",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                 "geometry_types": ["Point"]},
    )
    return {
        "artifact_id": record["artifact_id"], "version": record["version"],
        "checksum": record["checksum"]["value"],
    }


def _request():
    return {
        "route_id": "GN16879-01", "direction": "outbound",
        "route_parameters": {"travel_profile": "car"},
    }


def _checkpoint(stops_ref):
    return {
        "stops_artifact": stops_ref,
        "parsed_route": {
            "route": {"route_id": "GN16879-01", "origin": "Kikuyu Town",
                      "destination": "Eastleigh Section 3"},
            "directions": [{
                "direction": "outbound",
                "instructions": [{
                    "instruction_type": "road", "source_text": "Waiyaki Way",
                    "normalized_text": "waiyaki way",
                }],
            }],
        },
    }


def _overpass_transport(endpoint, payload, timeout, user_agent):
    from urllib.parse import parse_qs
    query = parse_qs(payload.decode())["data"][0]
    if "way(id:101)" in query:
        assert "rel(bw.routeways)" in query
        elements = [{
            "type": "way", "id": 101, "version": 7,
            "timestamp": "2026-12-12T00:00:00Z",
            "geometry": [{"lon": 36.8, "lat": -1.3}, {"lon": 36.81, "lat": -1.31}],
            "tags": {"highway": "primary", "name": "Provider Route Road"},
        }]
    else:
        assert 'way["highway"]' in query
        assert "waiyaki" in query.casefold()
        elements = [{
            "type": "way", "id": 202, "version": 3,
            "timestamp": "2026-12-11T00:00:00Z",
            "geometry": [{"lon": 36.82, "lat": -1.32}, {"lon": 36.83, "lat": -1.33}],
            "tags": {"highway": "primary", "name": "Waiyaki Way"},
        }, {
            "type": "relation", "id": 303, "version": 1,
            "tags": {"type": "restriction", "restriction": "no_left_turn"},
            "members": [
                {"type": "way", "ref": 202, "role": "from"},
                {"type": "way", "ref": 203, "role": "to"},
            ],
        }, {
            "type": "way", "id": 203, "version": 2,
            "timestamp": "2026-12-11T00:00:00Z",
            "geometry": [{"lon": 36.83, "lat": -1.33}, {"lon": 36.84, "lat": -1.34}],
            "tags": {"highway": "secondary", "name": "Restriction Support Road"},
        }]
    return json.dumps({
        "osm3s": {"timestamp_osm_base": "2026-12-13T00:00:00Z"},
        "elements": elements,
    }).encode()


def test_source_stage_routes_then_acquires_only_provider_way_ids_and_archives_review_queue():
    foundry = FakeFoundry()
    stops_ref = _seed_stops(foundry)
    calls = []
    def transport(*args):
        calls.append(args)
        return _overpass_transport(*args)

    handler = create_gazette_source_acquisition_handler(overpass_transport=transport)
    result = handler(
        foundry=foundry,
        scope=SimpleNamespace(job_id="job-123", worker_id="worker-a"),
        artifacts=None, request=_request(), checkpoint=_checkpoint(stops_ref),
    )

    assert len(foundry.network_route_runner.calls) == 1
    cell, capability, actor_id = foundry.network_route_runner.calls[0]
    assert actor_id == "worker-a"
    assert cell["inputs"]["stops"]["artifact"]["artifact_id"] == "stops.input"
    assert capability["capability_id"] == "network.route"
    assert len(calls) == 2
    assert result["outcome"] == "continue"
    assert result["run_ids"] == ["run-123"]
    assert result["checkpoint_updates"]["osm_acquisition"]["requested_way_count"] == 1
    assert result["checkpoint_updates"]["osm_acquisition"]["missing_way_ids"] == []
    assert result["checkpoint_updates"]["route_approval_status"] == "not_approved"

    queue_ref = result["checkpoint_updates"]["road_review_queue"]
    queue_record = foundry.get_artifact(queue_ref["artifact_id"], queue_ref["version"])
    queue = json.loads(foundry.read_artifact(queue_record))
    assert queue["workflow"] == "gazette-route-reconstruction-review"
    assert queue["instructions"][0]["candidates"][0]["source_id"] == "way/202"
    assert queue["instructions"][0]["selected_source_id"] is None
    assert queue_record["metadata"]["source_roads_artifact"]["artifact_id"].startswith("gazette-job-job-123-osm-")
    roads_ref = result["checkpoint_updates"]["osm_artifacts"]["roads"]
    roads_record = foundry.get_artifact(roads_ref["artifact_id"], roads_ref["version"])
    roads = json.loads(foundry.read_artifact(roads_record))
    named_candidate = next(feature for feature in roads["features"] if feature["properties"]["osm_id"] == 202)
    assert named_candidate["properties"]["gazette_name_candidate"] is True
    support_candidate = next(feature for feature in roads["features"] if feature["properties"]["osm_id"] == 203)
    assert support_candidate["properties"]["restriction_member_support"] is True
    assert support_candidate["properties"]["gazette_name_candidate"] is False
    assert result["checkpoint_updates"]["osm_acquisition"]["gazette_named_road_candidate_count"] == 1
    restriction_ref = result["checkpoint_updates"]["osm_artifacts"]["restrictions"]
    restriction_record = foundry.get_artifact(restriction_ref["artifact_id"], restriction_ref["version"])
    restriction_doc = json.loads(foundry.read_artifact(restriction_record))
    assert [item["id"] for item in restriction_doc["features"]] == [303]
    raw_ref = result["checkpoint_updates"]["osm_artifacts"]["raw"]
    raw_record = foundry.get_artifact(raw_ref["artifact_id"], raw_ref["version"])
    raw_bundle = json.loads(foundry.read_artifact(raw_record))
    assert "provider_route_way_acquisition" in raw_bundle
    assert "gazette_named_road_acquisition" in raw_bundle


def test_source_stage_does_not_call_overpass_when_route_run_has_no_osm_ids():
    foundry = FakeFoundry()
    original_execute = foundry.network_route_runner.execute
    def no_ids(**kwargs):
        result = original_execute(**kwargs)
        route_record = foundry.get_artifact("run.route", "1.0.0")
        route_record["metadata"]["provider_provenance"]["osm_way_ids"] = []
        return result
    foundry.network_route_runner.execute = no_ids
    called = []
    handler = create_gazette_source_acquisition_handler(
        overpass_transport=lambda *args: called.append(args) or b"{}",
    )
    stops_ref = _seed_stops(foundry)
    try:
        handler(
            foundry=foundry, scope=SimpleNamespace(job_id="job-123", worker_id="worker-a"),
            artifacts=None, request=_request(), checkpoint=_checkpoint(stops_ref),
        )
    except RuntimeError as error:
        assert "no valid OSM way IDs" in str(error)
    else:
        raise AssertionError("Expected route source acquisition to fail closed.")
    assert called == []
