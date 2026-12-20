from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

ROOT = Path(__file__).resolve().parents[2]


def _schema_context():
    schema_dir = ROOT / "schema"
    schemas = {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in schema_dir.glob("*.schema.json")
    }
    registry = Registry()
    for schema in schemas.values():
        registry = registry.with_resource(
            schema["$id"],
            Resource.from_contents(schema, default_specification=DRAFT202012),
        )
    return schemas, registry


def test_network_route_contract_matches_canonical_schema():
    schemas, registry = _schema_context()
    contract = json.loads(
        (ROOT / "capabilities/network.route/1.0.0.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(
        schemas["capability.schema.json"],
        registry=registry,
        format_checker=FormatChecker(),
    ).validate(contract)


def test_network_route_v1_is_explicitly_provider_dependent_and_non_cacheable():
    contract = json.loads(
        (ROOT / "capabilities/network.route/1.0.0.json").read_text(encoding="utf-8")
    )
    assert contract["determinism"] == "nondeterministic"
    assert contract["cache_policy"] == "disabled"
    assert [port["port_id"] for port in contract["input_ports"]] == ["stops"]
    assert [port["port_id"] for port in contract["output_ports"]] == ["route", "legs"]
    assert contract["parameter_schema"]["additionalProperties"] is False


def test_network_route_fails_closed_on_partial_or_synthetic_results():
    contract = json.loads(
        (ROOT / "capabilities/network.route/1.0.0.json").read_text(encoding="utf-8")
    )
    requirements = " ".join(contract["validation_requirements"]).lower()
    assert "straight-line geometry" in requirements
    assert "partial route" in requirements
    assert "unsupported constraints" in requirements
