from __future__ import annotations

import hashlib
import json
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest

from tessellatum_foundry import LocalFoundry
from tessellatum_foundry.api.network_route import create_server
from tessellatum_foundry.sources.source_schematic import (
    SourceSchematicError,
    persist_source_schematic,
)
from tessellatum_foundry.storage.evidence import EvidenceRecordStore


def bundle():
    text = (
        "TRANSPORT ROUTE REVIEW\n"
        "The service runs from Kikuyu Town to Eastleigh Section 3.\n"
        "Coordinates noted: -1.2345, 36.8219.\n"
    )
    start_a = text.index("Kikuyu Town")
    start_b = text.index("Eastleigh Section 3")
    start_c = text.index("-1.2345, 36.8219")
    relation_start = text.index("from Kikuyu Town")
    line_2_end = text.index("\n", start_a)
    line_3_end = text.index("\n", start_c)
    schematic = {
        "schema": "tessellatum.spatial-source-schematic",
        "schema_version": "0.1.0",
        "interpretation_status": "draft_candidates_only",
        "source": {
            "file_name": "route-notes.txt",
            "media_type": "text/plain",
            "character_count": len(text),
            "text_retained": True,
        },
        "blocks": [
            {"block_id": "block-1", "kind": "heading", "text": "TRANSPORT ROUTE REVIEW",
             "line_start": 1, "line_end": 1},
        ],
        "observations": [
            {
                "observation_id": "obs-1", "type": "place_mention", "value": "Kikuyu Town",
                "evidence": {"line_start": 2, "line_end": 2, "char_start": start_a,
                             "char_end": line_2_end, "quote": text[start_a:line_2_end]},
                "extraction_method": "deterministic_pattern_v1", "status": "candidate",
                "entity_id": "entity-1",
            },
            {
                "observation_id": "obs-2", "type": "place_mention", "value": "Eastleigh Section 3",
                "evidence": {"line_start": 2, "line_end": 2, "char_start": start_b,
                             "char_end": line_2_end, "quote": text[start_b:line_2_end]},
                "extraction_method": "deterministic_pattern_v1", "status": "candidate",
                "entity_id": "entity-2",
            },
            {
                "observation_id": "obs-3", "type": "coordinate_pair", "value": "-1.2345, 36.8219",
                "evidence": {"line_start": 3, "line_end": 3, "char_start": start_c,
                             "char_end": line_3_end, "quote": text[start_c:line_3_end]},
                "extraction_method": "deterministic_pattern_v1", "status": "candidate",
                "axis_order": "unresolved",
            },
        ],
        "entities": [
            {"entity_id": "entity-1", "entity_type": "place", "label": "Kikuyu Town",
             "observation_ids": ["obs-1"]},
            {"entity_id": "entity-2", "entity_type": "place", "label": "Eastleigh Section 3",
             "observation_ids": ["obs-2"]},
        ],
        "relationships": [
            {"relationship_id": "rel-1", "predicate": "routes_to",
             "source_entity_id": "entity-1", "target_entity_id": "entity-2",
             "evidence": {"line_start": 2, "line_end": 2, "char_start": relation_start,
                          "char_end": line_2_end}, "status": "candidate"},
        ],
        "spatial_references": [
            {"observation_id": "obs-3", "raw_value": "-1.2345, 36.8219",
             "axis_order": "unresolved", "crs": "unknown", "geometry_status": "not_constructed"},
        ],
        "conflicts": [],
        "gaps": [],
        "limitations": ["Candidate extraction only."],
    }
    return {
        "file_name": "route-notes.txt",
        "media_type": "text/plain",
        "extracted_text": text,
        "schematic": schematic,
    }


def test_source_schematic_persists_artifacts_and_typed_evidence_lineage(tmp_path: Path):
    foundry = LocalFoundry(tmp_path / "foundry")
    result = persist_source_schematic(foundry, bundle())
    scope_id = hashlib.sha256(b"foundry-api-service").hexdigest()[:24]
    store = EvidenceRecordStore(foundry.artifacts.root / "evidence" / scope_id, foundry.contracts)

    source = store.get_record("source", result["source"]["record_id"], "1.0.0")
    acquisition = store.get_record("acquisition", result["acquisition"]["record_id"], "1.0.0")
    observation = store.get_record(
        "observation", result["evidence"]["observations"][2]["record_id"], "1.0.0"
    )
    claim = store.get_record("claim", result["evidence"]["claims"][0]["record_id"], "1.0.0")
    text_artifact = foundry.get_artifact(
        result["artifacts"]["extracted_text"]["artifact_id"], "1.0.0"
    )
    schematic_artifact = foundry.get_artifact(
        result["artifacts"]["schematic"]["artifact_id"], "1.0.0"
    )

    assert result["status"] == "stored_for_review"
    assert result["counts"] == {
        "observations": 4, "source_observations": 3, "relationship_assertions": 1,
        "entities": 2, "relationships": 1, "conflicts": 0
    }
    assert source["payload"]["licence"] == "not_declared"
    assert acquisition["source_ref"] == result["source"]
    assert len(acquisition["payload"]["artifact_refs"]) == 2
    coordinate_start = bundle()["extracted_text"].index("-1.2345")
    coordinate_end = bundle()["extracted_text"].index("\n", coordinate_start)
    assert observation["payload"]["locator"] == (
        f"line:3;utf16-code-units:{coordinate_start}-{coordinate_end}"
    )
    assert observation["payload"]["spatial_interpretation"]["crs"] == "unknown"
    assert claim["payload"]["proposition"] == (
        "Source text describes Kikuyu Town routes_to Eastleigh Section 3."
    )
    assert claim["payload"]["supporting_observation_refs"] == [
        *result["evidence"]["observations"][:2], result["evidence"]["observations"][3]
    ]
    assert foundry.read_artifact(text_artifact).decode("utf-8") == bundle()["extracted_text"]
    assert json.loads(foundry.read_artifact(schematic_artifact))["schema_version"] == "0.1.0"


def test_source_schematic_rejects_forged_character_locator(tmp_path: Path):
    request = bundle()
    request["schematic"]["observations"][0]["evidence"]["char_start"] += 1
    with pytest.raises(SourceSchematicError, match="does not match its cited source line"):
        persist_source_schematic(LocalFoundry(tmp_path / "foundry"), request)


def test_source_schematic_rejects_approved_or_unknown_schema_payload(tmp_path: Path):
    request = bundle()
    request["schematic"]["interpretation_status"] = "approved"
    with pytest.raises(SourceSchematicError, match="Only unapproved draft"):
        persist_source_schematic(LocalFoundry(tmp_path / "foundry"), request)


API_TOKEN = "source-schematic-test-token-with-more-than-32-chars"


def _start_api(tmp_path: Path):
    server = create_server(
        data_dir=tmp_path / "api-data",
        api_token=API_TOKEN,
        provider_api_key="unused-in-test",
        host="127.0.0.1",
        port=0,
        network_route_worker=object(),
        vector_buffer_worker=object(),
        vector_reproject_worker=object(),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_address[1]}"


def _post_schematic(base_url: str, payload: dict, token: str = API_TOKEN):
    request = urllib.request.Request(
        f"{base_url}/v1/sources/schematics",
        data=json.dumps({**payload, "actor_id": "route-tool-test-user"}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_source_schematic_http_ingestion_requires_service_authentication(tmp_path: Path):
    server, thread, base_url = _start_api(tmp_path)
    try:
        status, result = _post_schematic(base_url, bundle(), token="invalid")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 401
    assert result["error"]["code"] == "unauthorized"


def test_source_schematic_http_ingestion_persists_evidence_and_artifacts(tmp_path: Path):
    server, thread, base_url = _start_api(tmp_path)
    try:
        status, result = _post_schematic(base_url, bundle())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 201, result
    assert result["status"] == "stored_for_review"
    assert result["counts"] == {
        "observations": 4, "source_observations": 3, "relationship_assertions": 1,
        "entities": 2, "relationships": 1, "conflicts": 0
    }
    assert result["artifacts"]["extracted_text"]["checksum"]
    assert result["artifacts"]["schematic"]["checksum"]
    assert len(result["evidence"]["observations"]) == 4
    assert len(result["evidence"]["claims"]) == 1


def test_source_schematic_http_ingestion_rejects_forged_source_metadata(tmp_path: Path):
    payload = bundle()
    payload["schematic"]["source"]["file_name"] = "different-file.txt"
    server, thread, base_url = _start_api(tmp_path)
    try:
        status, result = _post_schematic(base_url, payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert status == 422
    assert result["error"]["code"] == "source_schematic_rejected"

def test_source_schematic_validates_browser_utf16_offsets_with_supplementary_unicode(tmp_path: Path):
    request = bundle()
    request["extracted_text"] = "🌍 " + request["extracted_text"]
    request["schematic"]["source"]["character_count"] = (
        len(request["extracted_text"].encode("utf-16-le")) // 2
    )
    for observation in request["schematic"]["observations"]:
        observation["evidence"]["char_start"] += 3
        observation["evidence"]["char_end"] += 3
    for relationship in request["schematic"]["relationships"]:
        relationship["evidence"]["char_start"] += 3
        relationship["evidence"]["char_end"] += 3

    result = persist_source_schematic(LocalFoundry(tmp_path / "foundry"), request)
    assert result["counts"]["observations"] == 4
    assert result["status"] == "stored_for_review"


def test_source_schematic_accepts_non_route_relationship_evidence(tmp_path: Path):
    request = bundle()
    source_text = request["extracted_text"].replace(
        "The service runs from Kikuyu Town to Eastleigh Section 3.",
        "Kikuyu Town connects to Eastleigh Section 3.",
    )
    request["extracted_text"] = source_text
    relation_start = source_text.index("Kikuyu Town connects")
    relation_end = source_text.index("\\n", relation_start)
    relationship = request["schematic"]["relationships"][0]
    relationship["predicate"] = "connects_to"
    relationship["evidence"] = {
        "line_start": 2,
        "line_end": 2,
        "char_start": relation_start,
        "char_end": relation_end,
    }
    for observation in request["schematic"]["observations"]:
        value = observation["value"]
        start = source_text.index(value)
        end = source_text.index("\\n", start)
        observation["evidence"].update({
            "line_start": 2 if observation["observation_id"] in {"obs-1", "obs-2"} else 3,
            "line_end": 2 if observation["observation_id"] in {"obs-1", "obs-2"} else 3,
            "char_start": start,
            "char_end": end,
            "quote": source_text[start:end],
        })
    request["schematic"]["source"]["character_count"] = len(source_text)
    result = persist_source_schematic(LocalFoundry(tmp_path / "foundry"), request)
    assert result["counts"]["relationships"] == 1
