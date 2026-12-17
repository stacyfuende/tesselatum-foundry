from __future__ import annotations

import hashlib
import json

import pytest

from tessellatum_foundry.execution.stage_effects import PostgresStageEffectLedger
from tessellatum_foundry.execution.stage_effect_reconciliation import (
    PostgresStageEffectReconciliationEvidenceVerifier,
)


class _Catalog:
    def __init__(self, content: bytes, *, role: str = "gazette_stage_effect_reconciliation_evidence",
                 tenant_id: str = "tenant-a", project_id: str = "project-a"):
        self.content = content
        self.checksum = hashlib.sha256(content).hexdigest()
        self.role = role
        self.tenant_id = tenant_id
        self.project_id = project_id

    def get(self, *, tenant_id: str, project_id: str, artifact_id: str, version: str):
        assert (artifact_id, version) == ("artifact:proof", "1.0.0")
        return {
            "scope": {"tenant_id": self.tenant_id, "project_id": self.project_id},
            "artifact": {
                "media_type": "application/json",
                "metadata": {"artifact_role": self.role},
                "checksum": {"algorithm": "sha256", "value": self.checksum},
            },
        }

    def read_bytes(self, **_kwargs):
        return self.content


def _evidence(content: bytes) -> dict[str, str]:
    return {
        "method": "provider_receipt",
        "reference": "provider-request-abc",
        "artifact_id": "artifact:proof",
        "version": "1.0.0",
        "checksum": hashlib.sha256(content).hexdigest(),
    }


def _document() -> bytes:
    return json.dumps({
        "effect_id": "effect:abc",
        "method": "provider_receipt",
        "provider_reference": "provider-request-abc",
        "verified_result": {"provider_status": "completed", "output_artifact_id": "artifact:out"},
    }).encode("utf-8")


def test_evidence_verifier_extracts_result_from_scoped_immutable_artifact():
    content = _document()
    verifier = PostgresStageEffectReconciliationEvidenceVerifier(_Catalog(content))
    result = verifier.verify_and_extract(
        _evidence(content), tenant_id="tenant-a", project_id="project-a",
        effect_id="effect:abc",
    )
    assert result == {
        "provider_status": "completed",
        "output_artifact_id": "artifact:out",
    }


@pytest.mark.parametrize("role", ["", "ordinary_document", "gazette_stage_effect_reconciliation_evidence "])
def test_evidence_verifier_rejects_artifacts_without_exact_evidence_role(role):
    content = _document()
    verifier = PostgresStageEffectReconciliationEvidenceVerifier(_Catalog(content, role=role))
    with pytest.raises(ValueError, match="immutable reconciliation evidence"):
        verifier.verify_and_extract(
            _evidence(content), tenant_id="tenant-a", project_id="project-a",
            effect_id="effect:abc",
        )


def test_evidence_verifier_rejects_cross_tenant_catalog_record():
    content = _document()
    verifier = PostgresStageEffectReconciliationEvidenceVerifier(
        _Catalog(content, tenant_id="tenant-b")
    )
    with pytest.raises(ValueError, match="outside the authorized scope"):
        verifier.verify_and_extract(
            _evidence(content), tenant_id="tenant-a", project_id="project-a",
            effect_id="effect:abc",
        )


def test_evidence_verifier_rejects_checksum_mismatch():
    content = _document()
    verifier = PostgresStageEffectReconciliationEvidenceVerifier(_Catalog(content))
    evidence = _evidence(content)
    evidence["checksum"] = "0" * 64
    with pytest.raises(ValueError, match="immutable reconciliation evidence"):
        verifier.verify_and_extract(
            evidence, tenant_id="tenant-a", project_id="project-a",
            effect_id="effect:abc",
        )


def test_evidence_verifier_rejects_effect_or_provider_reference_mismatch():
    content = _document()
    verifier = PostgresStageEffectReconciliationEvidenceVerifier(_Catalog(content))
    with pytest.raises(ValueError, match="does not prove this effect"):
        verifier.verify_and_extract(
            _evidence(content), tenant_id="tenant-a", project_id="project-a",
            effect_id="effect:other",
        )
    evidence = _evidence(content)
    evidence["reference"] = "different-provider-request"
    with pytest.raises(ValueError, match="does not prove this effect"):
        verifier.verify_and_extract(
            evidence, tenant_id="tenant-a", project_id="project-a",
            effect_id="effect:abc",
        )


def test_evidence_verifier_rehashes_the_bytes_returned_by_storage():
    content = _document()
    catalog = _Catalog(content)
    catalog.read_bytes = lambda **_kwargs: b'{"tampered":true}'
    verifier = PostgresStageEffectReconciliationEvidenceVerifier(catalog)
    with pytest.raises(ValueError, match="bytes failed checksum"):
        verifier.verify_and_extract(
            _evidence(content), tenant_id="tenant-a", project_id="project-a",
            effect_id="effect:abc",
        )


def test_stage_effect_record_adapter_preserves_json_timestamp_strings():
    record = PostgresStageEffectLedger._row({
        "effect_id": "effect:abc",
        "created_at": "2026-12-17T10:00:00+00:00",
        "updated_at": "2026-12-17T10:01:00+00:00",
        "resolved_at": None,
        "request": {},
        "result": {},
        "reconciliation_evidence": {},
    })
    assert record["created_at"] == "2026-12-17T10:00:00+00:00"
    assert record["updated_at"] == "2026-12-17T10:01:00+00:00"
