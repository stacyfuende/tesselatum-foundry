"""Trusted API boundary for evidence-bound stage-effect reconciliation."""
from __future__ import annotations

from typing import Any, Protocol

from tessellatum_foundry.api.identity import (
    PrincipalResolver,
    reject_untrusted_scope,
    resolve_principal,
)
from tessellatum_foundry.api.reconciliation_assertion import ReconciliationAssertionSigner


class StageEffectReconciliationEvidenceVerifier(Protocol):
    """Verify immutable evidence bytes and derive the provider result from them."""

    def verify_and_extract(
        self, evidence: dict[str, str], *, tenant_id: str,
        project_id: str, effect_id: str,
    ) -> dict[str, Any]:
        """Return the result proven by the evidence Artifact; raise on any mismatch."""
        ...


class PostgresStageEffectReconciliationEvidenceVerifier:
    """Verify immutable provider evidence and extract its recorded outcome."""

    def __init__(self, artifact_catalog: Any) -> None:
        if artifact_catalog is None:
            raise ValueError("A tenant-scoped Artifact catalog is required.")
        self._catalog = artifact_catalog

    def verify_and_extract(
        self, evidence: dict[str, str], *, tenant_id: str,
        project_id: str, effect_id: str,
    ) -> dict[str, Any]:
        import hashlib
        import json

        reference = {
            key: evidence[key] for key in ("artifact_id", "version", "checksum")
        }
        record = self._catalog.get(
            tenant_id=tenant_id, project_id=project_id,
            artifact_id=reference["artifact_id"], version=reference["version"],
        )
        if not isinstance(record, dict) or record.get("scope") != {
            "tenant_id": tenant_id, "project_id": project_id
        }:
            raise ValueError("Evidence Artifact is outside the authorized scope.")
        artifact = record.get("artifact")
        if not isinstance(artifact, dict):
            raise ValueError("Evidence Artifact catalog record is malformed.")
        checksum = artifact.get("checksum") or {}
        metadata = artifact.get("metadata") or {}
        if (
            artifact.get("media_type") != "application/json"
            or metadata.get("artifact_role") != "gazette_stage_effect_reconciliation_evidence"
            or checksum.get("algorithm") != "sha256"
            or checksum.get("value") != reference["checksum"]
        ):
            raise ValueError("Artifact is not a matching immutable reconciliation evidence record.")
        content = self._catalog.read_bytes(
            tenant_id=tenant_id, project_id=project_id,
            artifact_id=reference["artifact_id"], version=reference["version"],
        )
        if not isinstance(content, bytes) or hashlib.sha256(content).hexdigest() != reference["checksum"]:
            raise ValueError("Reconciliation evidence bytes failed checksum verification.")
        try:
            document = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("Reconciliation evidence must be valid UTF-8 JSON.") from error
        if (
            not isinstance(document, dict)
            or document.get("effect_id") != effect_id
            or document.get("method") != evidence["method"]
            or document.get("provider_reference") != evidence["reference"]
            or not isinstance(document.get("verified_result"), dict)
            or not document["verified_result"]
        ):
            raise ValueError("Evidence Artifact does not prove this effect and provider reference.")
        return document["verified_result"]


def resolve_stage_effect_reconciliation(
    repository: Any,
    resolver: PrincipalResolver,
    evidence_verifier: StageEffectReconciliationEvidenceVerifier,
    assertion_signer: ReconciliationAssertionSigner,
    *,
    authorization: str | None,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Authenticate analyst, verify evidence and invoke the signed DB capability.

    The caller supplies no result payload. The trusted verifier extracts it from
    the immutable evidence Artifact after checking scope, role and checksum.
    """
    principal = resolve_principal(
        resolver, authorization, action="gazette.reconciliation.resolve"
    )
    reject_untrusted_scope(payload, principal)
    if set(payload) != {"effect_id", "evidence"}:
        raise ValueError("Supply exactly effect_id and evidence.")
    effect_id = payload["effect_id"]
    evidence = payload["evidence"]
    if not isinstance(effect_id, str) or not effect_id.strip():
        raise ValueError("effect_id is required.")
    if not isinstance(evidence, dict) or set(evidence) != {
        "method", "reference", "artifact_id", "version", "checksum"
    }:
        raise ValueError("Evidence must identify method, provider reference and immutable Artifact.")
    if any(not isinstance(value, str) or not value.strip() for value in evidence.values()):
        raise ValueError("Evidence fields must be non-empty strings.")
    result = evidence_verifier.verify_and_extract(
        evidence,
        tenant_id=principal.tenant_id,
        project_id=principal.project_id,
        effect_id=effect_id,
    )
    if not isinstance(result, dict) or not result:
        raise ValueError("Verified evidence did not yield a provider result.")
    assertion = assertion_signer.issue(
        principal, effect_id=effect_id, evidence=evidence, result=result
    )
    return repository.resolve_reconciliation(assertion=assertion)
