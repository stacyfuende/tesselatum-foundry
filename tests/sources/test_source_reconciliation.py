from __future__ import annotations

from pathlib import Path

import pytest

from tessellatum_foundry import LocalFoundry
from tessellatum_foundry.sources.source_reconciliation import (
    SourceReconciliationError,
    persist_source_reconciliation,
)
from tessellatum_foundry.sources.source_schematic import persist_source_schematic
from tests.sources.test_source_schematic import bundle


def _source(foundry, file_name: str, actor: str):
    request = bundle()
    request["file_name"] = file_name
    request["schematic"]["source"]["file_name"] = file_name
    return persist_source_schematic(foundry, request, created_by=actor)


def _model(first, second):
    return {
        "schema": "tessellatum.spatial-source-reconciliation",
        "schema_version": "0.1.0",
        "interpretation_status": "draft_candidates_only",
        "sources": [
            first["artifacts"]["schematic"],
            second["artifacts"]["schematic"],
        ],
        "entities": [
            {
                "candidate_id": "candidate-place-1",
                "entity_type": "place",
                "label": "Kikuyu Town",
                "source_observations": [
                    {"source_artifact_id": first["artifacts"]["schematic"]["artifact_id"], "observation_id": "obs-1"},
                    {"source_artifact_id": second["artifacts"]["schematic"]["artifact_id"], "observation_id": "obs-1"},
                ],
                "match_status": "candidate_exact_normalised_label",
            }
        ],
        "relationships": [],
        "corroborations": [
            {
                "candidate_id": "corroboration-1",
                "status": "candidate",
                "basis": "same_entity_label_observed_in_multiple_sources",
            }
        ],
        "conflicts": [],
        "limitations": [
            "Exact normalised labels only; aliases and transliterations are not merged.",
            "No candidate identity or relationship is approved automatically.",
        ],
    }


def test_reconciliation_is_immutable_and_retry_idempotent(tmp_path: Path):
    foundry = LocalFoundry(tmp_path / "foundry")
    actor = "actor-one"
    first = _source(foundry, "first.txt", actor)
    second = _source(foundry, "second.txt", actor)
    model = _model(first, second)
    request = {
        "sources": [first["artifacts"]["schematic"], second["artifacts"]["schematic"]],
        "reconciliation": model,
    }

    created = persist_source_reconciliation(foundry, request, created_by=actor)
    retried = persist_source_reconciliation(foundry, request, created_by=actor)

    assert created["status"] == "stored_for_review"
    assert created["created"] is True
    assert retried["created"] is False
    assert retried["artifact"] == created["artifact"]
    assert created["counts"] == {
        "sources": 2, "entities": 1, "relationships": 0,
        "corroborations": 1, "conflicts": 0,
    }
    artifact = foundry.get_artifact(
        created["artifact"]["artifact_id"], created["artifact"]["version"]
    )
    assert artifact["metadata"]["artifact_role"] == "spatial_source_reconciliation"
    assert artifact["created_by"] == actor


def test_reconciliation_rejects_cross_actor_source_artifact(tmp_path: Path):
    foundry = LocalFoundry(tmp_path / "foundry")
    first = _source(foundry, "first.txt", "actor-one")
    second = _source(foundry, "second.txt", "actor-two")
    request = {
        "sources": [first["artifacts"]["schematic"], second["artifacts"]["schematic"]],
        "reconciliation": _model(first, second),
    }

    with pytest.raises(SourceReconciliationError, match="owned by the authenticated actor"):
        persist_source_reconciliation(foundry, request, created_by="actor-one")


def test_reconciliation_requires_exact_source_set(tmp_path: Path):
    foundry = LocalFoundry(tmp_path / "foundry")
    first = _source(foundry, "first.txt", "actor-one")
    second = _source(foundry, "second.txt", "actor-one")
    model = _model(first, second)
    model["sources"] = [first["artifacts"]["schematic"]]
    request = {
        "sources": [first["artifacts"]["schematic"], second["artifacts"]["schematic"]],
        "reconciliation": model,
    }

    with pytest.raises(SourceReconciliationError, match="exactly match"):
        persist_source_reconciliation(foundry, request, created_by="actor-one")


def test_reconciliation_rejects_approved_model(tmp_path: Path):
    foundry = LocalFoundry(tmp_path / "foundry")
    first = _source(foundry, "first.txt", "actor-one")
    second = _source(foundry, "second.txt", "actor-one")
    model = _model(first, second)
    model["interpretation_status"] = "approved"
    request = {
        "sources": [first["artifacts"]["schematic"], second["artifacts"]["schematic"]],
        "reconciliation": model,
    }

    with pytest.raises(SourceReconciliationError, match="unapproved draft"):
        persist_source_reconciliation(foundry, request, created_by="actor-one")
