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
    source_schematics: dict[tuple[str, str], dict[str, Any]] = {}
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
        source_schematics[key] = stored

    model_sources = model.get("sources")
    if not isinstance(model_sources, list):
        raise SourceReconciliationError("reconciliation.sources must identify its contributing source Artifacts.")
    model_source_refs: set[tuple[str, str]] = set()
    source_key_by_id: dict[str, tuple[str, str]] = {}
    for item in model_sources:
        if (not isinstance(item, dict) or not {"artifact_id", "version", "source_id"} <= set(item)
                or set(item) - {"artifact_id", "version", "source_id", "file_name", "media_type"}
                or not all(isinstance(item[key], str) and item[key].strip()
                           for key in ("artifact_id", "version", "source_id"))):
            raise SourceReconciliationError(
                "Each reconciliation source must identify its source_id, artifact_id and version."
            )
        key = (item["artifact_id"], item["version"])
        if item["source_id"] in source_key_by_id or key in model_source_refs:
            raise SourceReconciliationError("Reconciliation source IDs and Artifact references must be unique.")
        model_source_refs.add(key)
        source_key_by_id[item["source_id"]] = key
        stored_source = source_schematics.get(key)
        if stored_source is None:
            raise SourceReconciliationError("A reconciliation source is not part of the verified source set.")
        source_metadata = stored_source.get("source", {})
        if item.get("file_name") not in (None, source_metadata.get("file_name")):
            raise SourceReconciliationError("Reconciliation source file_name does not match its source schematic.")
        if item.get("media_type") not in (None, source_metadata.get("media_type")):
            raise SourceReconciliationError("Reconciliation source media_type does not match its source schematic.")
    if model_source_refs != seen or len(model_sources) != len(normalized_refs):
        raise SourceReconciliationError("Reconciliation source references must exactly match the verified source set.")

    observation_ids_by_source = {
        source_id: {item["observation_id"] for item in source_schematics[key].get("observations", [])}
        for source_id, key in source_key_by_id.items()
    }
    source_relationships_by_id = {
        source_id: {
            item["relationship_id"]: item
            for item in source_schematics[key].get("relationships", [])
        }
        for source_id, key in source_key_by_id.items()
    }
    relationship_ids_by_source = {
        source_id: set(items)
        for source_id, items in source_relationships_by_id.items()
    }
    model_observations = model.get("observations")
    if not isinstance(model_observations, list) or len(model_observations) > 10000:
        raise SourceReconciliationError("observations must be an array of at most 10,000 source-linked observations.")
    for observation in model_observations:
        if not isinstance(observation, dict):
            raise SourceReconciliationError("Every reconciled observation must be an object.")
        source_id = observation.get("source_id")
        observation_id = observation.get("observation_id")
        if source_id not in observation_ids_by_source or observation_id not in observation_ids_by_source[source_id]:
            raise SourceReconciliationError("A reconciled observation does not resolve to an observation in its source Artifact.")

    entities = model["entities"]
    entity_by_id: dict[str, dict[str, Any]] = {}
    for entity in entities:
        if not isinstance(entity, dict) or not isinstance(entity.get("entity_id"), str):
            raise SourceReconciliationError("Every reconciled entity must have an entity_id.")
        entity_id = entity["entity_id"]
        if entity_id in entity_by_id:
            raise SourceReconciliationError("Reconciled entity IDs must be unique.")
        source_ids = entity.get("source_ids")
        observation_refs = entity.get("observation_refs")
        if (not isinstance(source_ids, list) or not source_ids
                or any(source_id not in source_key_by_id for source_id in source_ids)
                or len(set(source_ids)) != len(source_ids)
                or not isinstance(observation_refs, list)):
            raise SourceReconciliationError("Reconciled entities must identify their contributing sources and observations.")
        for reference in observation_refs:
            if (not isinstance(reference, dict)
                    or reference.get("source_id") not in source_ids
                    or reference.get("observation_id") not in observation_ids_by_source.get(reference.get("source_id"), set())):
                raise SourceReconciliationError("An entity observation reference does not resolve to its source Artifact.")
        entity_by_id[entity_id] = entity

    model_relationships = model["relationships"]
    relationship_by_id: dict[str, dict[str, Any]] = {}
    for relationship in model_relationships:
        if not isinstance(relationship, dict):
            raise SourceReconciliationError("Every reconciled relationship must be an object.")
        relationship_id = relationship.get("relationship_id")
        source_id = relationship.get("source_id")
        source_relationship = (
            source_relationships_by_id.get(source_id, {}).get(relationship.get("source_relationship_id"))
            if isinstance(source_id, str) else None
        )
        if (not isinstance(relationship_id, str) or not relationship_id
                or relationship_id in relationship_by_id
                or source_relationship is None
                or relationship.get("predicate") != source_relationship.get("predicate")
                or relationship.get("evidence") != source_relationship.get("evidence")
                or relationship.get("source_entity_id") not in entity_by_id
                or relationship.get("target_entity_id") not in entity_by_id
                or source_id not in entity_by_id[relationship["source_entity_id"]].get("source_ids", [])
                or source_id not in entity_by_id[relationship["target_entity_id"]].get("source_ids", [])):
            raise SourceReconciliationError("A reconciled relationship does not match its source claim, evidence and candidate entities.")
        relationship_by_id[relationship_id] = relationship

    for conflict in model["conflicts"]:
        if not isinstance(conflict, dict) or not isinstance(conflict.get("claims"), list):
            raise SourceReconciliationError("Every unresolved conflict must retain its source relationship claims.")
        for claim in conflict["claims"]:
            relationship = relationship_by_id.get(claim.get("relationship_id")) if isinstance(claim, dict) else None
            if (relationship is None or claim.get("source_id") != relationship.get("source_id")
                    or claim.get("predicate") != relationship.get("predicate")):
                raise SourceReconciliationError("A conflict claim does not resolve to its source relationship and predicate.")
    for corroboration in model["corroborations"]:
        if (not isinstance(corroboration, dict)
                or corroboration.get("entity_id") not in entity_by_id
                or not isinstance(corroboration.get("source_ids"), list)
                or not set(corroboration["source_ids"]) <= set(entity_by_id[corroboration["entity_id"]].get("source_ids", []))):
            raise SourceReconciliationError("A corroboration must resolve to its candidate entity and contributing sources.")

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
