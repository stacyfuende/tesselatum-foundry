"""Persist RouteTool source schematics as immutable Foundry evidence."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from tessellatum_foundry.storage.evidence import EvidenceRecordStore


MAX_SOURCE_TEXT_CHARS = 200_000
MAX_OBSERVATIONS = 1_000
MAX_ENTITIES = 1_000
MAX_RELATIONSHIPS = 250
MAX_CONFLICTS = 250
SCHEMATIC_SCHEMA = "tessellatum.spatial-source-schematic"
SCHEMATIC_VERSION = "0.1.0"


class SourceSchematicError(ValueError):
    """Raised when an uploaded source schematic is incomplete or untraceable."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _record_ref(record: dict[str, Any]) -> dict[str, str]:
    return {"record_id": record["record_id"], "version": record["version"]}


def _validate_source_bundle(request: dict[str, Any]) -> tuple[str, str, str, dict[str, Any]]:
    if not isinstance(request, dict) or set(request) != {
        "file_name", "media_type", "extracted_text", "schematic"
    }:
        raise SourceSchematicError(
            "Request must contain only file_name, media_type, extracted_text and schematic."
        )
    file_name = request["file_name"]
    media_type = request["media_type"]
    source_text = request["extracted_text"]
    schematic = request["schematic"]
    if not isinstance(file_name, str) or not file_name.strip() or len(file_name) > 255:
        raise SourceSchematicError("file_name must be a non-empty string of at most 255 characters.")
    if any(ord(char) < 32 for char in file_name):
        raise SourceSchematicError("file_name contains unsupported control characters.")
    if not isinstance(media_type, str) or not media_type.strip() or len(media_type) > 128:
        raise SourceSchematicError("media_type must be a non-empty media type.")
    if not isinstance(source_text, str) or not source_text or len(source_text) > MAX_SOURCE_TEXT_CHARS:
        raise SourceSchematicError("extracted_text must contain between 1 and 200,000 characters.")
    if "\x00" in source_text:
        raise SourceSchematicError("extracted_text contains a null character.")
    if not isinstance(schematic, dict):
        raise SourceSchematicError("schematic must be a JSON object.")
    if schematic.get("schema") != SCHEMATIC_SCHEMA or schematic.get("schema_version") != SCHEMATIC_VERSION:
        raise SourceSchematicError("Unsupported spatial schematic schema or version.")
    if schematic.get("interpretation_status") != "draft_candidates_only":
        raise SourceSchematicError("Only unapproved draft candidate schematics can be ingested.")
    source = schematic.get("source")
    if not isinstance(source, dict) or source.get("file_name") != file_name or source.get("media_type") != media_type:
        raise SourceSchematicError("Schematic source metadata does not match the submitted source.")
    if source.get("character_count") != len(source_text.encode("utf-16-le")) // 2:
        raise SourceSchematicError("Schematic character count does not match extracted_text.")
    _validate_observations(source_text, schematic)
    return file_name, media_type, source_text, schematic


def _utf16_offset_map(source_text: str) -> dict[int, int]:
    """Map browser UTF-16 code-unit offsets to Python code-point offsets."""
    offsets = {0: 0}
    units = 0
    for index, character in enumerate(source_text, start=1):
        units += 2 if ord(character) > 0xFFFF else 1
        offsets[units] = index
    return offsets


def _validate_observations(source_text: str, schematic: dict[str, Any]) -> None:
    offset_map = _utf16_offset_map(source_text)
    observations = schematic.get("observations")
    entities = schematic.get("entities")
    relationships = schematic.get("relationships")
    conflicts = schematic.get("conflicts")
    if not isinstance(observations, list) or len(observations) > MAX_OBSERVATIONS:
        raise SourceSchematicError("observations must be an array of at most 1,000 items.")
    if not isinstance(entities, list) or len(entities) > MAX_ENTITIES:
        raise SourceSchematicError("entities must be an array of at most 1,000 items.")
    if not isinstance(relationships, list) or len(relationships) > MAX_RELATIONSHIPS:
        raise SourceSchematicError("relationships must be an array of at most 250 items.")
    if not isinstance(conflicts, list) or len(conflicts) > MAX_CONFLICTS:
        raise SourceSchematicError("conflicts must be an array of at most 250 items.")

    observation_ids: set[str] = set()
    for item in observations:
        if not isinstance(item, dict):
            raise SourceSchematicError("Every observation must be an object.")
        observation_id = item.get("observation_id")
        value = item.get("value")
        evidence = item.get("evidence")
        if not isinstance(observation_id, str) or not observation_id or observation_id in observation_ids:
            raise SourceSchematicError("Observation IDs must be unique non-empty strings.")
        if not isinstance(value, str) or not value.strip() or not isinstance(evidence, dict):
            raise SourceSchematicError("Every observation requires a value and source evidence locator.")
        start = evidence.get("char_start")
        end = evidence.get("char_end")
        line = evidence.get("line_start")
        if (
            isinstance(start, bool) or not isinstance(start, int)
            or isinstance(end, bool) or not isinstance(end, int)
            or isinstance(line, bool) or not isinstance(line, int)
            or start < 0 or end < start or end > len(source_text.encode("utf-16-le")) // 2 or line < 1
        ):
            raise SourceSchematicError(f"Observation {observation_id} has an invalid character or line locator.")
        if start not in offset_map or end not in offset_map:
            raise SourceSchematicError(f"Observation {observation_id} splits a Unicode character in its locator.")
        start_index = offset_map[start]
        end_index = offset_map[end]
        actual_line = source_text.count("\n", 0, start_index) + 1
        if actual_line != line:
            raise SourceSchematicError(f"Observation {observation_id} line number does not match its character locator.")
        line_end = source_text.find("\n", start_index)
        if line_end < 0:
            line_end = len(source_text)
        if end_index != line_end or value not in source_text[start_index:end_index]:
            raise SourceSchematicError(f"Observation {observation_id} does not match its cited source line.")
        quote = evidence.get("quote")
        if quote is not None and (
            not isinstance(quote, str)
            or not source_text[start_index:end_index].startswith(quote)
        ):
            raise SourceSchematicError(f"Observation {observation_id} quote does not match the source.")
        observation_ids.add(observation_id)

    entity_ids: set[str] = set()
    for entity in entities:
        if not isinstance(entity, dict):
            raise SourceSchematicError("Every entity must be an object.")
        entity_id = entity.get("entity_id")
        refs = entity.get("observation_ids")
        if not isinstance(entity_id, str) or not entity_id or entity_id in entity_ids:
            raise SourceSchematicError("Entity IDs must be unique non-empty strings.")
        if not isinstance(refs, list) or not refs or any(ref not in observation_ids for ref in refs):
            raise SourceSchematicError(f"Entity {entity_id} must reference existing observations.")
        entity_ids.add(entity_id)

    relationship_ids: set[str] = set()
    for relationship in relationships:
        if (
            not isinstance(relationship, dict)
            or relationship.get("source_entity_id") not in entity_ids
            or relationship.get("target_entity_id") not in entity_ids
            or not isinstance(relationship.get("predicate"), str)
            or not isinstance(relationship.get("relationship_id"), str)
            or not relationship.get("relationship_id")
            or relationship.get("relationship_id") in relationship_ids
        ):
            raise SourceSchematicError("Every relationship must have a unique ID and connect two existing entities.")
        relationship_ids.add(relationship["relationship_id"])
        evidence = relationship.get("evidence")
        if not isinstance(evidence, dict):
            raise SourceSchematicError("Every relationship requires a source evidence locator.")
        start, end, line = (
            evidence.get("char_start"), evidence.get("char_end"), evidence.get("line_start")
        )
        if (
            isinstance(start, bool) or not isinstance(start, int)
            or isinstance(end, bool) or not isinstance(end, int)
            or isinstance(line, bool) or not isinstance(line, int)
            or start not in offset_map or end not in offset_map
        ):
            raise SourceSchematicError("A relationship has an invalid source evidence locator.")
        start_index, end_index = offset_map[start], offset_map[end]
        line_end = source_text.find("\\n", start_index)
        if line_end < 0:
            line_end = len(source_text)
        if (
            source_text.count("\\n", 0, start_index) + 1 != line
            or end_index != line_end
            or "from" not in source_text[start_index:end_index].lower()
        ):
            raise SourceSchematicError("A relationship locator does not match its cited source line.")

    for conflict in conflicts:
        refs = conflict.get("observation_ids") if isinstance(conflict, dict) else None
        if not isinstance(refs, list) or not refs or any(ref not in observation_ids for ref in refs):
            raise SourceSchematicError("Every conflict must reference existing observations.")


def persist_source_schematic(
    foundry: Any,
    request: dict[str, Any],
    *,
    created_by: str = "foundry-api-service",
) -> dict[str, Any]:
    """Store extracted source text, its schematic and source-linked evidence records."""
    file_name, media_type, source_text, schematic = _validate_source_bundle(request)
    scope_id = hashlib.sha256(created_by.encode("utf-8")).hexdigest()[:24]
    evidence_store = EvidenceRecordStore(
        foundry.artifacts.root / "evidence" / scope_id, foundry.artifacts.contracts
    )
    bundle_id = uuid.uuid4().hex
    created_at = _now()
    source_id = f"source-{scope_id}-{bundle_id}"
    acquisition_id = f"acquisition-{scope_id}-{bundle_id}"
    source_uri = f"urn:tessellatum:route-tool:source:{scope_id}:{bundle_id}"
    source_bytes = source_text.encode("utf-8")
    schematic_bytes = json.dumps(
        schematic, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    source_artifact = foundry.store_artifact(
        artifact_id=f"source.{scope_id}.{bundle_id}.text",
        version="1.0.0",
        content=source_bytes,
        created_by=created_by,
        media_type="text/plain",
        format_name="Extracted source text",
        metadata={
            "artifact_role": "source_text_extraction",
            "source_file_name": file_name,
            "source_media_type": media_type,
            "extraction_method": "route-tool-browser-text-extraction",
        },
    )
    schematic_artifact = foundry.store_artifact(
        artifact_id=f"source.{scope_id}.{bundle_id}.schematic",
        version="1.0.0",
        content=schematic_bytes,
        created_by=created_by,
        media_type="application/json",
        format_name="Tessellatum spatial source schematic",
        metadata={
            "artifact_role": "spatial_source_schematic",
            "schema": SCHEMATIC_SCHEMA,
            "schema_version": SCHEMATIC_VERSION,
            "source_file_name": file_name,
        },
    )
    source_record = evidence_store.put_record({
        "record_type": "source",
        "record_id": source_id,
        "version": "1.0.0",
        "created_at": created_at,
        "created_by": created_by,
        "payload": {
            "source_type": "user_supplied_document",
            "publisher": "User-provided source; publisher not independently verified",
            "uri": source_uri,
            "licence": "not_declared",
            "description": f"Extracted text from user-supplied file {file_name}. Original binary was not submitted.",
        },
    })
    acquisition_record = evidence_store.put_record({
        "record_type": "acquisition",
        "record_id": acquisition_id,
        "version": "1.0.0",
        "created_at": created_at,
        "created_by": created_by,
        "source_ref": _record_ref(source_record),
        "payload": {
            "retrieved_at": created_at,
            "artifact_refs": [
                {"artifact_id": source_artifact["artifact_id"], "version": source_artifact["version"]},
                {"artifact_id": schematic_artifact["artifact_id"], "version": schematic_artifact["version"]},
            ],
            "collector": "route-tool-browser-text-extraction",
            "parameters": {
                "source_file_name": file_name,
                "source_media_type": media_type,
                "extraction_method": "deterministic_pattern_v1",
                "source_text_sha256": hashlib.sha256(source_bytes).hexdigest(),
                "schematic_schema": SCHEMATIC_SCHEMA,
                "schematic_version": SCHEMATIC_VERSION,
                "original_binary_retained": False,
                "source_offset_encoding": "utf-16-code-units",
            },
            "coverage_notes": [
                "The acquisition contains browser-extracted text, not the original uploaded binary.",
                "Observations are draft candidates; the extraction is not semantic verification.",
                "Uninterpreted images, scans, handwriting and embedded geometry are not represented.",
            ],
        },
    })

    source_offset_map = _utf16_offset_map(source_text)
    observation_refs: dict[str, dict[str, str]] = {}
    observation_records = []
    for index, observation in enumerate(schematic["observations"], start=1):
        evidence = observation["evidence"]
        record_id = f"observation-{bundle_id}-{index}"
        value = observation["value"]
        spatial_interpretation = None
        if observation.get("type") == "coordinate_pair":
            spatial_interpretation = {
                "raw_value": value,
                "axis_order": observation.get("axis_order", "unresolved"),
                "crs": "unknown",
                "geometry_status": "not_constructed",
            }
        payload = {
            "locator": f"line:{evidence['line_start']};utf16-code-units:{evidence['char_start']}-{evidence['char_end']}",
            "observed_value": {
                "type": observation.get("type", "unclassified"),
                "value": value,
                "status": observation.get("status", "candidate"),
                **({"entity_id": observation["entity_id"]} if observation.get("entity_id") else {}),
            },
            "extraction_method": observation.get("extraction_method", "deterministic_pattern_v1"),
            "original_text": evidence.get("quote") or source_text[source_offset_map[evidence["char_start"]]:source_offset_map[evidence["char_end"]]],
        }
        if spatial_interpretation is not None:
            payload["spatial_interpretation"] = spatial_interpretation
        record = evidence_store.put_record({
            "record_type": "observation",
            "record_id": record_id,
            "version": "1.0.0",
            "created_at": created_at,
            "created_by": created_by,
            "source_ref": _record_ref(source_record),
            "acquisition_ref": _record_ref(acquisition_record),
            "observed_at": created_at,
            "payload": payload,
        })
        observation_refs[observation["observation_id"]] = _record_ref(record)
        observation_records.append(record)

    entity_by_id = {entity["entity_id"]: entity for entity in schematic["entities"]}
    relationship_observation_refs: dict[str, dict[str, str]] = {}
    relationship_observation_records = []
    for index, relationship in enumerate(schematic["relationships"], start=1):
        evidence = relationship["evidence"]
        start_index = source_offset_map[evidence["char_start"]]
        end_index = source_offset_map[evidence["char_end"]]
        source_entity = entity_by_id[relationship["source_entity_id"]]
        target_entity = entity_by_id[relationship["target_entity_id"]]
        proposition = (
            f"{source_entity['label']} {relationship['predicate']} {target_entity['label']}"
        )
        record = evidence_store.put_record({
            "record_type": "observation",
            "record_id": f"relationship-observation-{bundle_id}-{index}",
            "version": "1.0.0",
            "created_at": created_at,
            "created_by": created_by,
            "source_ref": _record_ref(source_record),
            "acquisition_ref": _record_ref(acquisition_record),
            "observed_at": created_at,
            "payload": {
                "locator": f"line:{evidence['line_start']};utf16-code-units:{evidence['char_start']}-{evidence['char_end']}",
                "observed_value": {
                    "type": "relationship_assertion",
                    "value": proposition,
                    "predicate": relationship["predicate"],
                    "status": relationship.get("status", "candidate"),
                },
                "extraction_method": "deterministic_relationship_pattern_v1",
                "original_text": source_text[start_index:end_index],
            },
        })
        relationship_observation_refs[relationship["relationship_id"]] = _record_ref(record)
        relationship_observation_records.append(record)

    claim_records = []
    for index, relationship in enumerate(schematic["relationships"], start=1):
        source_entity = entity_by_id[relationship["source_entity_id"]]
        target_entity = entity_by_id[relationship["target_entity_id"]]
        support_ids = list(dict.fromkeys(
            source_entity["observation_ids"] + target_entity["observation_ids"]
        ))
        supporting_refs = [observation_refs[item] for item in support_ids]
        supporting_refs.append(relationship_observation_refs[relationship["relationship_id"]])
        record = evidence_store.put_record({
            "record_type": "claim",
            "record_id": f"claim-{bundle_id}-{index}",
            "version": "1.0.0",
            "created_at": created_at,
            "created_by": created_by,
            "source_ref": _record_ref(source_record),
            "acquisition_ref": _record_ref(acquisition_record),
            "payload": {
                "proposition": (
                    f"Source text describes {source_entity['label']} "
                    f"{relationship['predicate']} {target_entity['label']}."
                ),
                "supporting_observation_refs": supporting_refs,
                "contradicting_observation_refs": [],
                "scope": {
                    "status": relationship.get("status", "candidate"),
                    "source_locator": (
                        f"line:{relationship['evidence']['line_start']}"
                        if isinstance(relationship.get("evidence"), dict) else None
                    ),
                    "meaning": "extracted source relationship; not independently verified",
                },
            },
        })
        claim_records.append(record)

    assessment_records = []
    for index, conflict in enumerate(schematic["conflicts"], start=1):
        refs = [observation_refs[item] for item in conflict["observation_ids"]]
        record = evidence_store.put_record({
            "record_type": "assessment",
            "record_id": f"assessment-{bundle_id}-{index}",
            "version": "1.0.0",
            "created_at": created_at,
            "created_by": created_by,
            "links": refs,
            "payload": {
                "outcome": "unresolved_source_conflict",
                "rationale": conflict.get("note", "Conflicting source observations require review."),
                "review_status": "unreviewed",
                "confidence_qualifier": "not_assessed",
                "alternatives": [conflict.get("conflict_type", "unclassified conflict")],
            },
        })
        assessment_records.append(record)

    def refs(records: list[dict[str, Any]]) -> list[dict[str, str]]:
        return [_record_ref(record) for record in records]

    return {
        "status": "stored_for_review",
        "source": _record_ref(source_record),
        "acquisition": _record_ref(acquisition_record),
        "artifacts": {
            "extracted_text": {
                "artifact_id": source_artifact["artifact_id"],
                "version": source_artifact["version"],
                "checksum": source_artifact["checksum"]["value"],
            },
            "schematic": {
                "artifact_id": schematic_artifact["artifact_id"],
                "version": schematic_artifact["version"],
                "checksum": schematic_artifact["checksum"]["value"],
            },
        },
        "evidence": {
            "observations": refs(observation_records + relationship_observation_records),
            "claims": refs(claim_records),
            "assessments": refs(assessment_records),
        },
        "counts": {
            "observations": len(observation_records) + len(relationship_observation_records),
            "source_observations": len(observation_records),
            "relationship_assertions": len(relationship_observation_records),
            "entities": len(schematic["entities"]),
            "relationships": len(claim_records),
            "conflicts": len(assessment_records),
        },
        "limitations": [
            "Only browser-extracted text is retained; the original binary file is not stored.",
            "All extracted observations and relationships remain unreviewed candidates.",
            "Coordinate pairs retain unknown CRS and axis order; no geometry is constructed.",
        ],
    }
