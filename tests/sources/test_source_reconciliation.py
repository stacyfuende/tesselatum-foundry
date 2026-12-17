from __future__ import annotations

from pathlib import Path

import pytest

from tessellatum_foundry import LocalFoundry
from tessellatum_foundry.sources.source_reconciliation import (
    SourceReconciliationError,
    persist_source_reconciliation,
)
from tessellatum_foundry.sources.source_schematic import persist_source_schematic


def _bundle(file_name: str, predicate: str = "connects_to"):
    sentence = ("Kikuyu Town connects to Eastleigh Section 3." if predicate == "connects_to"
                else "Kikuyu Town is adjacent to Eastleigh Section 3.")
    text = "ROUTE NOTES\n" + sentence + "\n"
    line_end = text.index("\n", text.index("Kikuyu Town"))
    first_start = text.index("Kikuyu Town")
    second_start = text.index("Eastleigh Section 3")
    relationship_start = first_start
    observations = []
    for observation_id, value, start in (
        ("obs-1", "Kikuyu Town", first_start),
        ("obs-2", "Eastleigh Section 3", second_start),
    ):
        observations.append({
            "observation_id": observation_id,
            "type": "place_mention",
            "value": value,
            "evidence": {
                "line_start": 2, "line_end": 2, "char_start": start,
                "char_end": line_end, "quote": text[start:line_end],
            },
            "extraction_method": "deterministic_pattern_v1",
            "status": "candidate",
        })
    return {
        "file_name": file_name,
        "media_type": "text/plain",
        "extracted_text": text,
        "schematic": {
            "schema": "tessellatum.spatial-source-schematic",
            "schema_version": "0.1.0",
            "interpretation_status": "draft_candidates_only",
            "source": {
                "file_name": file_name, "media_type": "text/plain",
                "character_count": len(text), "text_retained": True,
            },
            "observations": observations,
            "entities": [
                {"entity_id": "entity-1", "entity_type": "place", "label": "Kikuyu Town",
                 "observation_ids": ["obs-1"]},
                {"entity_id": "entity-2", "entity_type": "place", "label": "Eastleigh Section 3",
                 "observation_ids": ["obs-2"]},
            ],
            "relationships": [{
                "relationship_id": "rel-1", "predicate": predicate,
                "source_entity_id": "entity-1", "target_entity_id": "entity-2",
                "evidence": {"line_start": 2, "line_end": 2,
                             "char_start": relationship_start, "char_end": line_end},
                "status": "candidate",
            }],
            "conflicts": [],
        },
    }

def _ref(result):
    artifact = result["artifacts"]["schematic"]
    return {"artifact_id": artifact["artifact_id"], "version": artifact["version"]}


def _source(foundry, file_name: str, actor: str, predicate: str = "connects_to"):
    return persist_source_schematic(foundry, _bundle(file_name, predicate), created_by=actor)


def _model(first, second, second_predicate: str = "connects_to"):
    first_ref, second_ref = _ref(first), _ref(second)
    sources = [
        {**first_ref, "source_id": "source-1", "file_name": "first.txt", "media_type": "text/plain"},
        {**second_ref, "source_id": "source-2", "file_name": "second.txt", "media_type": "text/plain"},
    ]
    entities = [
        {
            "entity_id": "reconciled-entity-1", "entity_type": "place", "label": "Kikuyu Town",
            "source_ids": ["source-1", "source-2"], "source_labels": ["Kikuyu Town"],
            "observation_refs": [
                {"source_id": "source-1", "observation_id": "obs-1"},
                {"source_id": "source-2", "observation_id": "obs-1"},
            ],
        },
        {
            "entity_id": "reconciled-entity-2", "entity_type": "place", "label": "Eastleigh Section 3",
            "source_ids": ["source-1", "source-2"], "source_labels": ["Eastleigh Section 3"],
            "observation_refs": [
                {"source_id": "source-1", "observation_id": "obs-2"},
                {"source_id": "source-2", "observation_id": "obs-2"},
            ],
        },
    ]
    def relationship_evidence(sentence):
        source_text = "ROUTE NOTES\n" + sentence + "\n"
        relationship_start = source_text.index("Kikuyu Town")
        relationship_end = source_text.index("\\n", relationship_start)
        return {
            "line_start": 2, "line_end": 2,
            "char_start": relationship_start, "char_end": relationship_end,
        }

    relationships = [
        {
            "relationship_id": "reconciled-rel-1", "predicate": "connects_to",
            "evidence": relationship_evidence("Kikuyu Town connects to Eastleigh Section 3."),
            "source_entity_id": "reconciled-entity-1", "target_entity_id": "reconciled-entity-2",
            "source_id": "source-1", "source_relationship_id": "rel-1",
        },
        {
            "relationship_id": "reconciled-rel-2", "predicate": second_predicate,
            "evidence": relationship_evidence(
                "Kikuyu Town connects to Eastleigh Section 3." if second_predicate == "connects_to"
                else "Kikuyu Town is adjacent to Eastleigh Section 3."
            ),
            "source_entity_id": "reconciled-entity-1", "target_entity_id": "reconciled-entity-2",
            "source_id": "source-2", "source_relationship_id": "rel-1",
        },
    ]
    return {
        "schema": "tessellatum.spatial-source-reconciliation",
        "schema_version": "0.1.0",
        "interpretation_status": "draft_candidates_only",
        "sources": sources,
        "entities": entities,
        "observations": [
            {"observation_id": observation_id, "source_id": source_id}
            for source_id in ("source-1", "source-2")
            for observation_id in ("obs-1", "obs-2")
        ],
        "relationships": relationships,
        "corroborations": [{
            "entity_id": "reconciled-entity-1", "source_ids": ["source-1", "source-2"],
            "status": "candidate_match",
        }],
        "conflicts": [],
        "limitations": [
            "Exact normalised labels only; aliases and transliterations are not merged.",
            "No candidate identity or relationship is approved automatically.",
        ],
    }

def _request(first, second, model=None):
    return {
        "sources": [_ref(first), _ref(second)],
        "reconciliation": model if model is not None else _model(first, second),
    }


def test_reconciliation_is_immutable_and_retry_idempotent(tmp_path: Path):
    foundry = LocalFoundry(tmp_path / "foundry")
    actor = "actor-one"
    first = _source(foundry, "first.txt", actor)
    second = _source(foundry, "second.txt", actor)

    created = persist_source_reconciliation(foundry, _request(first, second), created_by=actor)
    retried = persist_source_reconciliation(foundry, _request(first, second), created_by=actor)

    assert created["status"] == "stored_for_review"
    assert created["created"] is True
    assert retried["created"] is False
    assert retried["artifact"] == created["artifact"]
    assert created["counts"] == {
        "sources": 2, "entities": 2, "relationships": 2,
        "corroborations": 1, "conflicts": 0,
    }
    artifact = foundry.get_artifact(created["artifact"]["artifact_id"], created["artifact"]["version"])
    assert artifact["metadata"]["artifact_role"] == "spatial_source_reconciliation"
    assert artifact["created_by"] == actor


def test_reconciliation_rejects_cross_actor_source_artifact(tmp_path: Path):
    foundry = LocalFoundry(tmp_path / "foundry")
    first = _source(foundry, "first.txt", "actor-one")
    second = _source(foundry, "second.txt", "actor-two")

    with pytest.raises(SourceReconciliationError, match="owned by the authenticated actor"):
        persist_source_reconciliation(foundry, _request(first, second), created_by="actor-one")


def test_reconciliation_requires_exact_source_set_and_versions(tmp_path: Path):
    foundry = LocalFoundry(tmp_path / "foundry")
    first = _source(foundry, "first.txt", "actor-one")
    second = _source(foundry, "second.txt", "actor-one")
    model = _model(first, second)
    model["sources"] = [_ref(first)]

    with pytest.raises(SourceReconciliationError, match="exactly match"):
        persist_source_reconciliation(foundry, _request(first, second, model), created_by="actor-one")


def test_reconciliation_rejects_approved_model(tmp_path: Path):
    foundry = LocalFoundry(tmp_path / "foundry")
    first = _source(foundry, "first.txt", "actor-one")
    second = _source(foundry, "second.txt", "actor-one")
    model = _model(first, second)
    model["interpretation_status"] = "approved"

    with pytest.raises(SourceReconciliationError, match="unapproved draft"):
        persist_source_reconciliation(foundry, _request(first, second, model), created_by="actor-one")


def test_reconciliation_http_endpoint_persists_actor_scoped_artifact(tmp_path: Path):
    import json
    import threading
    import urllib.request

    from tessellatum_foundry.api.network_route import create_server

    actor = "route-tool-test-user"
    foundry = LocalFoundry(tmp_path / "seed")
    first = _source(foundry, "first.txt", actor)
    second = _source(foundry, "second.txt", actor)
    request_body = _request(first, second)

    # Reuse the same data directory so the API can verify the previously stored sources.
    data_dir = tmp_path / "api-data"
    seeded = LocalFoundry(data_dir)
    first = _source(seeded, "first.txt", actor)
    second = _source(seeded, "second.txt", actor)
    request_body = _request(first, second)
    payload = {
        "actor_id": actor,
        "sources": request_body["sources"],
        "reconciliation": request_body["reconciliation"],
    }
    token = "source-reconciliation-api-test-token-over-32-chars"
    server = create_server(
        data_dir=data_dir,
        api_token=token,
        provider_api_key="unused-in-test",
        host="127.0.0.1",
        port=0,
        network_route_worker=object(),
        vector_buffer_worker=object(),
        vector_reproject_worker=object(),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/v1/sources/reconciliations",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            result = json.loads(response.read())
            assert response.status == 201
        assert result["status"] == "stored_for_review"
        assert result["created"] is True
        assert result["counts"]["sources"] == 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_reconciliation_rejects_fabricated_observation_reference(tmp_path: Path):
    foundry = LocalFoundry(tmp_path / "foundry")
    first = _source(foundry, "first.txt", "actor-one")
    second = _source(foundry, "second.txt", "actor-one")
    model = _model(first, second)
    model["entities"][0]["observation_refs"][0]["observation_id"] = "invented-observation"

    with pytest.raises(SourceReconciliationError, match="observation reference"):
        persist_source_reconciliation(foundry, _request(first, second, model), created_by="actor-one")


def test_reconciliation_preserves_conflicting_source_relationships(tmp_path: Path):
    import json

    foundry = LocalFoundry(tmp_path / "foundry")
    first = _source(foundry, "first.txt", "actor-one")
    second = _source(foundry, "second.txt", "actor-one", "adjacent_to")
    model = _model(first, second, "adjacent_to")
    model["conflicts"] = [{
        "conflict_id": "conflict-1",
        "conflict_type": "inconsistent_relationship_claims",
        "claims": [
            {"source_id": "source-1", "relationship_id": "reconciled-rel-1", "predicate": "connects_to"},
            {"source_id": "source-2", "relationship_id": "reconciled-rel-2", "predicate": "adjacent_to"},
        ],
        "status": "unresolved",
    }]
    result = persist_source_reconciliation(
        foundry, _request(first, second, model), created_by="actor-one"
    )
    artifact = foundry.get_artifact(result["artifact"]["artifact_id"], result["artifact"]["version"])
    stored = json.loads(foundry.read_artifact(artifact))
    assert stored["conflicts"][0]["status"] == "unresolved"
    assert {claim["predicate"] for claim in stored["conflicts"][0]["claims"]} == {
        "connects_to", "adjacent_to"
    }
