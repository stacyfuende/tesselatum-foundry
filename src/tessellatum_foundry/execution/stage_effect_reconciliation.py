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
        self, reference: dict[str, str], *, tenant_id: str,
        project_id: str, effect_id: str,
    ) -> dict[str, Any]:
        """Return the result proven by the evidence Artifact; raise on any mismatch."""
        ...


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
        {
            "artifact_id": evidence["artifact_id"],
            "version": evidence["version"],
            "checksum": evidence["checksum"],
        },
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
