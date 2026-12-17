"""Persist cross-source spatial reconciliation as an immutable Foundry Artifact."""

from __future__ import annotations

import hashlib
import json
from typing import Any

RECONCILIATION_SCHEMA = "tessellatum.spatial-source-reconciliation"
RECONCILIATION_VERSION = "0.1.0"
MAX_SOURCES = 50
MAX_MODEL_BYTES = 1_500_000


class SourceReconciliationError(ValueError):
    """Raised when a reconciliation cannot be safely linked to its source artifacts."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def persist_source_reconciliation(
    foundry: Any,
    request: dict[str, Any],
    *,
    created_by: str,
) -> dict[str, Any]:
    """Store a candidate reconciliation linked only to source schematics owned by its actor.

    Source schematic Artifacts are immutable. The reconciliation is also immutable;
    identical retries resolve to the same deterministic Artifact identity.
    """
    if not isinstance(created_by, str) or not created_by.strip():
        raise SourceReconciliationError("An authenticated created_by identity is required.")
    if not isinstance(request, dict) or set(request) != {"sources", "reconciliation"}:
        raise SourceReconciliationError("Request must contain only sources and reconciliation.")
    sources = request["sources"]
    model = request["reconciliation"]
    if not isinstance(sources, list) or not 2 <= len(sources) <= MAX_SOURCES:
        raise SourceReconciliationError("sources must contain between 2 and 50 source Artifact references.")
    if not isinstance(model, dict):
        raise SourceReconciliationError("reconciliation must be a JSON object.")
    if model.get("schema") != RECONCILIATION_SCHEMA or model.get("schema_version") != RECONCILIATION_VERSION:
        raise SourceReconciliationError("Unsupported reconciliation schema or version.")
    if model.get("interpretation_status") != "draft_candidates_only":
        raise SourceReconciliationError("Only unapproved draft reconciliations can be persisted.")
    for field, limit in (("entities", 5000), ("relationships", 5000),
                         ("corroborations", 5000), ("conflicts", 2000)):
        values = model.get(field)
        if not isinstance(values, list) or len(values) > limit:
            raise SourceReconciliationError(f"{field} must be an array of at most {limit} items.")
    if not isinstance(model.get("limitations"), list):
        raise SourceReconciliationError("limitations must be an array.")

    normalized_refs: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for reference in sources:
        if (
            not isinstance(reference, dict)
            or set(reference) != {"artifact_id", "version"}
            or not all(isinstance(reference[key], str) and reference[key].strip()
                       for key in ("artifact_id", "version"))
        ):
            raise SourceReconciliationError("Each source reference must contain artifact_id and version.")
        key = (reference["artifact_id"], reference["version"])
        if key in seen:
            raise SourceReconciliationError("Duplicate source Artifact references are not allowed.")
        seen.add(key)
        try:
            artifact = foundry.get_artifact(*key)
        except FileNotFoundError as error:
            raise SourceReconciliationError("A referenced source schematic Artifact does not exist.") from error
        metadata = artifact.get("metadata") or {}
        if (
            artifact.get("media_type") != "application/json"
            or metadata.get("artifact_role") != "spatial_source_schematic"
            or artifact.get("created_by") != created_by
        ):
            raise SourceReconciliationError(
                "Every source must be a spatial source schematic owned by the authenticated actor."
            )
        # Verify bytes before linking the source into a durable reconciliation.
        try:
            stored = json.loads(foundry.read_artifact(artifact).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            raise SourceReconciliationError("A referenced source schematic failed integrity or JSON validation.") from error
        if (
            stored.get("schema") != "tessellatum.spatial-source-schematic"
            or stored.get("schema_version") != "0.1.0"
            or stored.get("interpretation_status") != "draft_candidates_only"
        ):
            raise SourceReconciliationError("A referenced Artifact is not a supported draft source schematic.")
        normalized_refs.append({"artifact_id": key[0], "version": key[1]})

    model_sources = model.get("sources")
    if not isinstance(model_sources, list):
        raise SourceReconciliationError("reconciliation.sources must identify its contributing source Artifacts.")
    model_source_refs = set()
    for item in model_sources:
        if (not isinstance(item, dict) or not {"artifact_id", "version"} <= set(item)
                or set(item) - {"artifact_id", "version", "source_id", "file_name", "media_type"}
                or not all(isinstance(item[key], str) and item[key].strip()
                           for key in ("artifact_id", "version"))):
            raise SourceReconciliationError("Each reconciliation source must contain artifact_id and version only.")
        model_source_refs.add((item["artifact_id"], item["version"]))
    if model_source_refs != seen or len(model_sources) != len(normalized_refs):
        raise SourceReconciliationError("Reconciliation source references must exactly match the verified source set.")

    model_bytes = _canonical_json(model)
    if len(model_bytes) > MAX_MODEL_BYTES:
        raise SourceReconciliationError("Reconciliation model exceeds the 1.5 MiB limit.")
    refs_bytes = _canonical_json(normalized_refs)
    digest = hashlib.sha256(refs_bytes + b"\n" + model_bytes).hexdigest()
    scope = hashlib.sha256(created_by.encode("utf-8")).hexdigest()[:24]
    artifact_id = f"source-reconciliation.{scope}.{digest[:32]}"

    try:
        existing = foundry.get_artifact(artifact_id, "1.0.0")
    except FileNotFoundError:
        existing = None
    if existing is not None:
        existing_bytes = foundry.read_artifact(existing)
        if existing_bytes != model_bytes:
            raise SourceReconciliationError("Deterministic reconciliation identity already exists with different content.")
        artifact = existing
        created = False
    else:
        artifact = foundry.store_artifact(
            artifact_id=artifact_id,
            version="1.0.0",
            content=model_bytes,
            created_by=created_by,
            media_type="application/json",
            format_name="Tessellatum spatial source reconciliation",
            metadata={
                "artifact_role": "spatial_source_reconciliation",
                "schema": RECONCILIATION_SCHEMA,
                "schema_version": RECONCILIATION_VERSION,
                "source_artifact_refs": normalized_refs,
                "source_count": len(normalized_refs),
                "entity_count": len(model["entities"]),
                "relationship_count": len(model["relationships"]),
                "corroboration_count": len(model["corroborations"]),
                "conflict_count": len(model["conflicts"]),
                "interpretation_status": "draft_candidates_only",
                "content_sha256": digest,
            },
        )
        created = True

    return {
        "status": "stored_for_review",
        "created": created,
        "artifact": {
            "artifact_id": artifact["artifact_id"],
            "version": artifact["version"],
            "checksum": artifact["checksum"]["value"],
        },
        "source_artifacts": normalized_refs,
        "counts": {
            "sources": len(normalized_refs),
            "entities": len(model["entities"]),
            "relationships": len(model["relationships"]),
            "corroborations": len(model["corroborations"]),
            "conflicts": len(model["conflicts"]),
        },
        "limitations": [
            "Source artifacts are linked by immutable Artifact ID and version; their original binaries are not implied.",
            "Entity matches and relationship corroborations remain candidates, not approvals.",
            "Only source artifacts owned by the authenticated actor can be combined.",
            "The reconciliation is a snapshot; later source or model changes require a new immutable reconciliation.",
        ],
    }
