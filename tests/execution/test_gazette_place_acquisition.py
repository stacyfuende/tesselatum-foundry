from __future__ import annotations

import hashlib
import json
import re
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

from tessellatum_foundry.execution.gazette_place_acquisition import (
    create_gazette_place_acquisition_handler,
)

from tessellatum_foundry.execution.gazette_stage_handlers import (
    create_gazette_core_stage_handlers,
)


class FakeFoundry:
    def __init__(self):
        self.records = {}
        self.contents = {}

    def store_artifact(self, *, artifact_id, version, content, created_by,
                       media_type, format_name, spatial=None, rights=None, metadata=None, parent_refs=None):
        checksum = hashlib.sha256(content).hexdigest()
        record = {
            "artifact_id": artifact_id,
            "version": version,
            "checksum": {"algorithm": "sha256", "value": checksum},
            "created_by": created_by,
            "media_type": media_type,
            "format": format_name,
            "spatial": spatial,
            "rights": rights,
            "metadata": metadata or {},
            "parent_refs": parent_refs or [],
        }
        key = (artifact_id, version)
        if key in self.records and self.records[key] != record:
            raise ValueError("immutable Artifact conflict")
        self.records[key] = record
        self.contents[key] = content
        return record

    def get_artifact(self, artifact_id, version):
        return self.records[(artifact_id, version)]

    def read_artifact(self, record):
        return self.contents[(record["artifact_id"], record["version"])]


def _seed_stops(foundry, job_id):
    stops = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "stop-1",
             "geometry": {"type": "Point", "coordinates": [36.8, -1.3]}, "properties": {}},
            {"type": "Feature", "id": "stop-2",
             "geometry": {"type": "Point", "coordinates": [36.9, -1.2]}, "properties": {}},
        ],
    }
    record = foundry.store_artifact(
        artifact_id="gazette-stops", version="1.0.0",
        content=json.dumps(stops).encode(), created_by="worker-a",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        format_name="geojson",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                 "geometry_types": ["Point"]},
        metadata={"artifact_role": "gazette_route_stops", "job_id": job_id, "route_id": "GN16879-01", "direction": "outbound"},
    )
    return {
        "artifact_id": record["artifact_id"], "version": record["version"],
        "checksum": record["checksum"]["value"],
    }


def _parsed_route():
    return {
        "source": {"notice_number": "16879"},
        "route": {
            "route_id": "GN16879-01",
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "directions": [{
            "direction": "outbound",
            "instructions": [
                {"instruction_type": "road", "source_text": "Waiyaki Way"},
                {"instruction_type": "landmark", "source_text": "Waithaka"},
            ],
        }],
    }


def _seed_parsed_route(foundry, job_id, parsed=None):
    record = foundry.store_artifact(
        artifact_id="parsed-route",
        version="1.0.0",
        content=json.dumps({
            "route_id": "GN16879-01",
            "direction": "outbound",
            "parsed_route": parsed or _parsed_route(),
            "route_approval_status": "not_approved",
        }).encode(),
        created_by="worker-a",
        media_type="application/json",
        format_name="json",
        metadata={"artifact_role": "gazette_parsed_route_direction", "job_id": job_id, "route_id": "GN16879-01", "direction": "outbound"},
    )
    return {
        "artifact_id": record["artifact_id"],
        "version": record["version"],
        "checksum": record["checksum"]["value"],
    }


def _overpass_response():
    return json.dumps({
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {"type": "node", "id": 101, "version": 1, "timestamp": "2026-12-12T09:00:00Z",
             "lat": -1.3, "lon": 36.8, "tags": {"name": "Kikuyu Town", "place": "town"}},
            {"type": "node", "id": 102, "version": 1, "timestamp": "2026-12-12T09:00:00Z",
             "lat": -1.29, "lon": 36.81, "tags": {"name": "Waithaka", "place": "suburb"}},
        ],
    }).encode()


def test_place_acquisition_stores_raw_manifest_gazetteer_and_resolved_route():
    foundry = FakeFoundry()
    stops_ref = _seed_stops(foundry, "job-123")
    parsed_ref = _seed_parsed_route(foundry, "job-123")
    calls = []

    def transport(endpoint, payload, timeout, user_agent):
        query = parse_qs(payload.decode())["data"][0]
        calls.append(query)
        assert re.escape("Kikuyu Town") in query
        assert re.escape("Eastleigh Section 3") in query
        assert re.escape("Waithaka") in query
        return _overpass_response()

    handler = create_gazette_place_acquisition_handler(
        overpass_transport=transport, geocoder_transport=lambda *_: b"[]", geocoder_sleep=lambda _: None
    )
    result = handler(
        foundry=foundry,
        scope=SimpleNamespace(job_id="job-123", worker_id="worker-a"),
        artifacts=None,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint={"parsed_route": _parsed_route(), "parsed_route_artifact": parsed_ref, "stops_artifact": stops_ref},
    )

    assert len(calls) == 1
    assert result["outcome"] == "continue"
    assert result["checkpoint_updates"]["place_gazetteer_acquisition"]["candidate_feature_count"] == 2
    assert result["checkpoint_updates"]["place_gazetteer_acquisition"]["unresolved_place_names"] == [
        "Eastleigh Section 3",
    ]
    gazetteer_ref = result["checkpoint_updates"]["gazetteer_artifact"]
    gazetteer = foundry.get_artifact(gazetteer_ref["artifact_id"], gazetteer_ref["version"])
    assert gazetteer["metadata"]["artifact_role"] == "place_gazetteer"
    assert gazetteer["rights"]["license_id"] == "ODbL-1.0"
    assert gazetteer["rights"]["attribution"] == "© OpenStreetMap contributors"
    assert len(gazetteer["parent_refs"]) == 3
    document = json.loads(foundry.read_artifact(gazetteer))
    assert [feature["id"] for feature in document["features"]] == ["node/101", "node/102"]

    parsed_ref = result["checkpoint_updates"]["parsed_route_artifact"]
    parsed_record = foundry.get_artifact(parsed_ref["artifact_id"], parsed_ref["version"])
    parsed = json.loads(foundry.read_artifact(parsed_record))
    assert parsed["route"]["place_resolution"]["origin"]["matches"][0]["source_id"] == "node/101"
    assert parsed["directions"][0]["instructions"][1]["place_matches"][0]["source_id"] == "node/102"
    assert len(parsed_record["parent_refs"]) == 2

    roles = {record["metadata"]["artifact_role"] for record in foundry.records.values()}
    assert {"raw_place_source_response", "place_acquisition_manifest", "place_gazetteer",
            "gazette_parsed_route_with_place_candidates"}.issubset(roles)


def test_empty_osm_place_result_is_preserved_as_an_unresolved_gazetteer():
    foundry = FakeFoundry()
    stops_ref = _seed_stops(foundry, "job-124")
    parsed_ref = _seed_parsed_route(foundry, "job-124")
    handler = create_gazette_place_acquisition_handler(
        overpass_transport=lambda *_: json.dumps({"elements": []}).encode(),
        geocoder_transport=lambda *_: b"[]", geocoder_sleep=lambda _: None,
    )
    result = handler(
        foundry=foundry,
        scope=SimpleNamespace(job_id="job-124", worker_id="worker-a"),
        artifacts=None,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint={"parsed_route": _parsed_route(), "parsed_route_artifact": parsed_ref, "stops_artifact": stops_ref},
    )
    assert result["outcome"] == "continue"
    assert result["checkpoint_updates"]["place_gazetteer_acquisition"]["candidate_feature_count"] == 0
    assert set(result["checkpoint_updates"]["place_gazetteer_acquisition"]["unresolved_place_names"]) == {
        "Kikuyu Town", "Eastleigh Section 3", "Waithaka",
    }


def test_place_acquisition_rejects_invalid_stop_artifact_before_external_request():
    foundry = FakeFoundry()
    stops_ref = _seed_stops(foundry, "job-125")
    parsed_ref = _seed_parsed_route(foundry, "job-125")
    record = foundry.get_artifact(stops_ref["artifact_id"], stops_ref["version"])
    invalid = json.loads(foundry.read_artifact(record))
    invalid["features"][0]["geometry"]["coordinates"][0] = 999
    record["checksum"]["value"] = hashlib.sha256(json.dumps(invalid).encode()).hexdigest()
    stops_ref["checksum"] = record["checksum"]["value"]
    foundry.contents[(record["artifact_id"], record["version"])] = json.dumps(invalid).encode()
    called = []
    handler = create_gazette_place_acquisition_handler(
        overpass_transport=lambda *args: called.append(args) or b'{"elements":[]}',
        geocoder_transport=lambda *_: b"[]", geocoder_sleep=lambda _: None,
    )
    with pytest.raises(ValueError, match="WGS84"):
        handler(
            foundry=foundry,
            scope=SimpleNamespace(job_id="job-125", worker_id="worker-a"),
            artifacts=None,
            request={"route_id": "GN16879-01", "direction": "outbound"},
            checkpoint={"parsed_route": _parsed_route(), "parsed_route_artifact": parsed_ref, "stops_artifact": stops_ref},
        )
    assert called == []


def test_named_user_route_stops_are_candidates_with_separate_provenance():
    foundry = FakeFoundry()
    stops = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "terminal-a",
             "geometry": {"type": "Point", "coordinates": [36.8, -1.3]},
             "properties": {"name": "Kikuyu Town"}},
            {"type": "Feature", "id": "terminal-b",
             "geometry": {"type": "Point", "coordinates": [36.9, -1.2]},
             "properties": {"stop_name": "Eastleigh Section 3"}},
        ],
    }
    stops_record = foundry.store_artifact(
        artifact_id="named-stops", version="1.0.0",
        content=json.dumps(stops).encode(), created_by="owner",
        media_type="application/vnd.tessellatum.spatial-feature-collection+json",
        format_name="geojson",
        spatial={"kind": "vector", "crs": {"authority": "EPSG", "code": 4326},
                 "geometry_types": ["Point"]},
        metadata={"artifact_role": "gazette_route_stops", "job_id": "job-126", "route_id": "GN16879-01", "direction": "outbound"},
    )
    parsed_ref = _seed_parsed_route(foundry, "job-126")
    stops_ref = {
        "artifact_id": stops_record["artifact_id"],
        "version": stops_record["version"],
        "checksum": stops_record["checksum"]["value"],
    }
    handler = create_gazette_place_acquisition_handler(
        overpass_transport=lambda *_: json.dumps({"elements": []}).encode(),
        geocoder_transport=lambda *_: b"[]", geocoder_sleep=lambda _: None,
    )
    result = handler(
        foundry=foundry,
        scope=SimpleNamespace(job_id="job-126", worker_id="worker-a"),
        artifacts=None,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint={"parsed_route": _parsed_route(), "parsed_route_artifact": parsed_ref, "stops_artifact": stops_ref},
    )
    gazetteer_ref = result["checkpoint_updates"]["gazetteer_artifact"]
    gazetteer_record = foundry.get_artifact(gazetteer_ref["artifact_id"], gazetteer_ref["version"])
    gazetteer = json.loads(foundry.read_artifact(gazetteer_record))
    assert [feature["id"] for feature in gazetteer["features"]] == [
        "route-stop/terminal-a", "route-stop/terminal-b",
    ]
    assert gazetteer_record["rights"]["license_id"] == "user-supplied"
    assert gazetteer["features"][0]["properties"]["source_uri"].startswith(
        "urn:tessellatum:route-stop:"
    )
    parsed_ref = result["checkpoint_updates"]["parsed_route_artifact"]
    parsed_record = foundry.get_artifact(parsed_ref["artifact_id"], parsed_ref["version"])
    parsed = json.loads(foundry.read_artifact(parsed_record))
    assert parsed["route"]["place_resolution"]["origin"]["matches"][0]["source_id"] == "route-stop/terminal-a"
    assert parsed["route"]["place_resolution"]["destination"]["matches"][0]["source_id"] == "route-stop/terminal-b"


def test_source_first_place_acquisition_creates_provisional_stops_without_coordinates():
    foundry = FakeFoundry()
    parsed_ref = _seed_parsed_route(foundry, "job-source-first")
    geocoded = {
        "Kikuyu Town": [{"osm_type": "node", "osm_id": 701, "lon": "36.66", "lat": "-1.25",
                         "name": "Kikuyu Town", "display_name": "Kikuyu, Kenya", "importance": 0.8}],
        "Eastleigh Section 3": [{"osm_type": "node", "osm_id": 702, "lon": "36.86", "lat": "-1.27",
                                 "name": "Eastleigh Section 3", "display_name": "Eastleigh, Nairobi, Kenya", "importance": 0.7}],
        "Waithaka": [{"osm_type": "node", "osm_id": 703, "lon": "36.73", "lat": "-1.29",
                      "name": "Waithaka", "display_name": "Waithaka, Nairobi, Kenya", "importance": 0.6}],
    }
    geocoder_calls = []

    def geocoder_transport(url, timeout, user_agent):
        from urllib.parse import urlparse
        name = parse_qs(urlparse(url).query)["q"][0]
        geocoder_calls.append(name)
        return json.dumps(geocoded.get(name, [])).encode()

    handler = create_gazette_place_acquisition_handler(
        overpass_transport=lambda *_: _overpass_response(),
        geocoder_transport=geocoder_transport,
        geocoder_sleep=lambda _: None,
    )
    result = handler(
        foundry=foundry,
        scope=SimpleNamespace(job_id="job-source-first", worker_id="worker-a"),
        artifacts=None,
        request={
            "route_id": "GN16879-01", "direction": "outbound",
            "source": {"publication": "Kenya Gazette Vol. CXXVI No. 226"},
        },
        checkpoint={"parsed_route": _parsed_route(), "parsed_route_artifact": parsed_ref},
    )
    assert geocoder_calls == ["Kikuyu Town", "Eastleigh Section 3"]
    assert result["outcome"] == "continue"
    stops_ref = result["checkpoint_updates"]["stops_artifact"]
    stops_record = foundry.get_artifact(stops_ref["artifact_id"], stops_ref["version"])
    stops = json.loads(foundry.read_artifact(stops_record))
    assert [feature["properties"]["name"] for feature in stops["features"]] == [
        "Kikuyu Town", "Waithaka", "Eastleigh Section 3",
    ]
    assert [feature["properties"]["sequence"] for feature in stops["features"]] == [0, 1, 2]
    assert all(feature["properties"]["candidate_status"] == "provisional_unreviewed"
               for feature in stops["features"])
    assert stops["features"][1]["properties"]["candidate_role"] == "landmark"
    assert stops_record["metadata"]["candidate_status"] == "provisional_unreviewed"
    assert stops_record["metadata"]["discovery_provider"] == "Nominatim+Overpass"
    assert result["checkpoint_updates"]["place_gazetteer_acquisition"]["provisional_route_stop_count"] == 3


def test_source_first_ambiguous_intermediate_place_is_not_promoted_to_waypoint():
    foundry = FakeFoundry()
    parsed_ref = _seed_parsed_route(foundry, "job-source-ambiguous")
    geocoded = {
        "Kikuyu Town": [{"osm_type": "node", "osm_id": 701, "lon": "36.66", "lat": "-1.25",
                         "name": "Kikuyu Town", "display_name": "Kikuyu, Kenya", "importance": 0.8}],
        "Eastleigh Section 3": [{"osm_type": "node", "osm_id": 702, "lon": "36.86", "lat": "-1.27",
                                 "name": "Eastleigh Section 3", "display_name": "Eastleigh, Nairobi, Kenya", "importance": 0.7}],
    }

    def geocoder_transport(url, timeout, user_agent):
        from urllib.parse import urlparse
        name = parse_qs(urlparse(url).query)["q"][0]
        return json.dumps(geocoded.get(name, [])).encode()

    ambiguous_places = json.dumps({
        "osm3s": {"timestamp_osm_base": "2026-12-12T10:00:00Z"},
        "elements": [
            {"type": "node", "id": 801, "version": 1, "timestamp": "2026-12-12T09:00:00Z",
             "lat": -1.29, "lon": 36.73, "tags": {"name": "Waithaka", "place": "suburb"}},
            {"type": "node", "id": 802, "version": 1, "timestamp": "2026-12-12T09:00:00Z",
             "lat": -1.30, "lon": 36.74, "tags": {"name": "Waithaka", "place": "suburb"}},
        ],
    }).encode()
    handler = create_gazette_place_acquisition_handler(
        overpass_transport=lambda *_: ambiguous_places,
        geocoder_transport=geocoder_transport,
        geocoder_sleep=lambda _: None,
    )

    result = handler(
        foundry=foundry,
        scope=SimpleNamespace(job_id="job-source-ambiguous", worker_id="worker-a"),
        artifacts=None,
        request={
            "route_id": "GN16879-01", "direction": "outbound",
            "source": {"publication": "Kenya Gazette Vol. CXXVI No. 226"},
        },
        checkpoint={"parsed_route": _parsed_route(), "parsed_route_artifact": parsed_ref},
    )

    stops_ref = result["checkpoint_updates"]["stops_artifact"]
    stops_record = foundry.get_artifact(stops_ref["artifact_id"], stops_ref["version"])
    stops = json.loads(foundry.read_artifact(stops_record))
    assert [feature["properties"]["name"] for feature in stops["features"]] == [
        "Kikuyu Town", "Eastleigh Section 3",
    ]
    acquisition = result["checkpoint_updates"]["place_gazetteer_acquisition"]
    assert acquisition["provisional_route_stop_count"] == 2
    assert "Waithaka" in acquisition["unresolved_place_names"]

    gazetteer_ref = result["checkpoint_updates"]["gazetteer_artifact"]
    gazetteer_record = foundry.get_artifact(gazetteer_ref["artifact_id"], gazetteer_ref["version"])
    gazetteer = json.loads(foundry.read_artifact(gazetteer_record))
    waithaka_candidates = [
        feature for feature in gazetteer["features"]
        if feature.get("properties", {}).get("name") == "Waithaka"
    ]
    assert {feature["id"] for feature in waithaka_candidates} == {"node/801", "node/802"}
    resolved = result["checkpoint_updates"]["parsed_route"]
    waithaka_instruction = next(
        instruction
        for direction in resolved["directions"]
        for instruction in direction["instructions"]
        if instruction.get("source_text") == "Waithaka"
    )
    assert waithaka_instruction["place_matches"] == []
    assert len(waithaka_instruction["place_candidate_matches"]) == 2

    # Carry the actual source-acquisition output into the next workflow stage.
    # Ambiguous identities must become an explicit unresolved review entry,
    # rather than disappearing or becoming a provisional geometry anchor.
    review_result = create_gazette_core_stage_handlers()["place_review"](
        foundry=foundry,
        scope=SimpleNamespace(job_id="job-source-ambiguous", worker_id="worker-a"),
        artifacts=None,
        request={"route_id": "GN16879-01", "direction": "outbound"},
        checkpoint={
            "parsed_route": result["checkpoint_updates"]["parsed_route"],
            "gazetteer_artifact": result["checkpoint_updates"]["gazetteer_artifact"],
        },
    )
    assert review_result["outcome"] == "waiting_for_review"
    queue_ref = review_result["checkpoint_updates"]["place_review_queue"]
    queue_record = foundry.get_artifact(queue_ref["artifact_id"], queue_ref["version"])
    queue = json.loads(foundry.read_artifact(queue_record))
    ambiguous_entry = next(
        entry for entry in queue["entries"]
        if entry["gazette_text"] == "Waithaka"
    )
    # Both source-backed identities remain visible for analyst review, but
    # neither is selected or approved as a geometry anchor.
    assert ambiguous_entry["status"] == "pending_review"
    assert {candidate["source_id"] for candidate in ambiguous_entry["candidates"]} == {
        "node/801", "node/802",
    }
    assert all(candidate.get("anchor_approved") is not True
               for candidate in ambiguous_entry["candidates"])
    assert ambiguous_entry["selected_source_id"] is None
    assert queue["route_approval_status"] == "not_approved"




def test_gazette_text_to_place_review_keeps_discovery_provisional_and_ordered():
    from tessellatum_foundry.execution.gazette_stage_handlers import (
        create_gazette_core_stage_handlers,
    )
    from tessellatum_foundry.planning.gazette_route import parse_gazette_route

    foundry = FakeFoundry()
    request = {
        "route_id": "GN16879-01",
        "direction": "outbound",
        "source": {
            "publication": "Kenya Gazette Vol. CXXVI No. 226",
            "notice_number": "16879",
            "publication_date": "2024-12-20",
        },
        "route": {
            "route_id": "GN16879-01",
            "origin": "Kikuyu Town",
            "destination": "Eastleigh Section 3",
        },
        "outbound_text": "Waiyaki Way, Waithaka",
    }
    parsed = parse_gazette_route(
        source=request["source"],
        route=request["route"],
        outbound_text=request["outbound_text"],
    )
    assert parsed["directions"][0]["source_text"] == request["outbound_text"]
    assert [item["source_text"] for item in parsed["directions"][0]["instructions"]] == [
        "Waiyaki Way", "Waithaka",
    ]

    core = create_gazette_core_stage_handlers()
    scope = SimpleNamespace(job_id="job-text-to-review", worker_id="worker-a")
    parsed_stage = core["route_candidate"](
        foundry=foundry, scope=scope, artifacts=None,
        request=request, checkpoint={},
    )
    checkpoint = dict(parsed_stage["checkpoint_updates"])
    assert "stops_artifact" not in checkpoint

    geocoded = {
        "Kikuyu Town": [{
            "osm_type": "node", "osm_id": 701, "lon": "36.66", "lat": "-1.25",
            "name": "Kikuyu Town", "display_name": "Kikuyu, Kenya", "importance": 0.8,
        }],
        "Eastleigh Section 3": [{
            "osm_type": "node", "osm_id": 702, "lon": "36.86", "lat": "-1.27",
            "name": "Eastleigh Section 3", "display_name": "Eastleigh, Nairobi, Kenya",
            "importance": 0.7,
        }],
    }

    def geocoder_transport(url, timeout, user_agent):
        from urllib.parse import urlparse
        name = parse_qs(urlparse(url).query)["q"][0]
        return json.dumps(geocoded.get(name, [])).encode()

    place_stage = create_gazette_place_acquisition_handler(
        overpass_transport=lambda *_: _overpass_response(),
        geocoder_transport=geocoder_transport,
        geocoder_sleep=lambda _: None,
    )
    acquired = place_stage(
        foundry=foundry, scope=scope, artifacts=None,
        request=request, checkpoint=checkpoint,
    )
    checkpoint.update(acquired["checkpoint_updates"])

    stops_ref = checkpoint["stops_artifact"]
    stops_record = foundry.get_artifact(stops_ref["artifact_id"], stops_ref["version"])
    stops = json.loads(foundry.read_artifact(stops_record))
    assert [item["properties"]["name"] for item in stops["features"]] == [
        "Kikuyu Town", "Waithaka", "Eastleigh Section 3",
    ]
    assert [item["properties"]["sequence"] for item in stops["features"]] == [0, 1, 2]
    assert all(item["properties"]["candidate_status"] == "provisional_unreviewed"
               for item in stops["features"])

    gazetteer_ref = checkpoint["gazetteer_artifact"]
    review_result = core["place_review"](
        foundry=foundry, scope=scope, artifacts=None,
        request=request,
        checkpoint={
            "parsed_route": checkpoint["parsed_route"],
            "gazetteer_artifact": {
                **gazetteer_ref,
                "artifact_role": "place_gazetteer",
                "crs": {"authority": "EPSG", "code": 4326},
            },
        },
    )
    assert review_result["outcome"] == "waiting_for_review"
    queue_ref = review_result["checkpoint_updates"]["place_review_queue"]
    queue_record = foundry.get_artifact(queue_ref["artifact_id"], queue_ref["version"])
    queue = json.loads(foundry.read_artifact(queue_record))
    assert queue["route_approval_status"] == "not_approved"
    assert {entry["role"] for entry in queue["entries"]} >= {"origin", "destination"}
    assert all(entry["status"] == "pending_review" for entry in queue["entries"]
               if entry["role"] in {"origin", "destination"})
    landmark_entry = next(
        entry for entry in queue["entries"] if entry["gazette_text"] == "Waithaka"
    )
    assert landmark_entry["status"] == "pending_review"
    assert len(landmark_entry["candidates"]) == 1
    assert landmark_entry["candidates"][0].get("anchor_approved") is not True
