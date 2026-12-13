from __future__ import annotations

import json
from pathlib import Path

from tessellatum_foundry import LocalFoundry

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "valid"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_local_sdk_registers_and_reads_exact_definition_versions(tmp_path):
    foundry = LocalFoundry(tmp_path)
    cell = load_fixture("cell.valid.json")
    recipe = load_fixture("recipe.valid.json")

    cell_record = foundry.register_cell(cell, created_by="sdk-test")
    recipe_record = foundry.register_recipe(recipe, created_by="sdk-test")

    assert foundry.definitions.get_cell(cell["cell_id"], cell["version"]) == cell
    assert foundry.definitions.get_recipe(recipe["recipe_id"], recipe["version"]) == recipe
    assert cell_record["definition_ref"]["definition_id"] == cell["cell_id"]
    assert recipe_record["definition_ref"]["definition_id"] == recipe["recipe_id"]
    assert foundry.capabilities.get("vector.buffer", "1.0.0")["capability_id"] == "vector.buffer"
    assert foundry.implementations.require_conformant(
        implementation_id="vector-buffer-shapely",
        version="1.0.0",
        capability_id="vector.buffer",
        capability_version="1.0.0",
    )["conformance"]["status"] == "passed"


def test_local_sdk_exposes_persisted_artifact_store(tmp_path):
    foundry = LocalFoundry(tmp_path)
    content = {
        "type": "FeatureCollection",
        "features": [],
    }
    artifact = foundry.store_artifact(
        artifact_id="empty.features",
        version="1.0.0",
        content=json.dumps(content).encode(),
        created_by="sdk-test",
        media_type=(
            "application/vnd.tessellatum.spatial-feature-collection+json"
        ),
        format_name="Foundry Spatial Feature Collection JSON",
        spatial={
            "kind": "vector",
            "crs": {"authority": "EPSG", "code": 32737},
            "geometry_types": ["Point"],
        },
    )

    retrieved = foundry.get_artifact("empty.features", "1.0.0")

    assert retrieved == artifact
    assert json.loads(foundry.read_artifact(retrieved)) == content


def test_local_sdk_retrieves_persisted_validation_reports(tmp_path):
    foundry = LocalFoundry(tmp_path)
    report = load_fixture("validation-report.valid.json")
    stored = foundry.runs.save_validation_report(report)

    assert foundry.get_validation_report(report["report_id"]) == stored


def test_local_sdk_composes_exact_runners_for_both_vector_capabilities(tmp_path):
    foundry = LocalFoundry(tmp_path)

    assert set(foundry.cell_runners) == {
        ("vector.buffer", "1.0.0"),
        ("vector.reproject", "1.0.0"),
    }
    assert foundry.cell_runner.worker.capability_id == "vector.buffer"
    assert foundry.reproject_runner.worker.capability_id == "vector.reproject"
    assert foundry.recipes.cell_runners == foundry.cell_runners


def test_local_sdk_accepts_a_tenant_scoped_run_repository(tmp_path):
    class InjectedRunRepository:
        def create_queued_run(self, **kwargs):
            return kwargs

        def get_run(self, run_id):
            return {"run_id": run_id}

        def transition(self, run_id, **kwargs):
            return {"run_id": run_id, **kwargs}

        def save_validation_report(self, report):
            return report

        def get_validation_report(self, report_id):
            return {"report_id": report_id}

        def list_runs(self):
            return []

        def list_runs_for_recipe_execution(self, recipe_execution_id):
            return []

        def list_cache_candidates(self, cache_key):
            return []

    repository = InjectedRunRepository()
    foundry = LocalFoundry(tmp_path, run_repository=repository)

    assert foundry.runs is repository
    assert foundry.cell_runner.run_repository is repository
    assert foundry.reproject_runner.run_repository is repository
