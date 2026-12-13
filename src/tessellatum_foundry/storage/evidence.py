"""Immutable, source-neutral OSINT evidence record storage."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from tessellatum_foundry.validation.contracts import ContractRegistry


class EvidenceRecordIntegrityError(RuntimeError):
    """Raised when an evidence record is unreadable or fails integrity checks."""


class ImmutableEvidenceRecordError(RuntimeError):
    """Raised when an existing evidence record version is changed."""


class EvidenceRecordStore:
    """Persist immutable source, acquisition, observation, claim and assessment records."""

    def __init__(self, root: Path, contracts: ContractRegistry | None = None) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.contracts = contracts or ContractRegistry()

    def put_record(self, record: dict[str, Any]) -> dict[str, Any]:
        """Validate and persist one exact evidence-record version."""
        candidate = dict(record)
        candidate.pop("checksum", None)
        checksum = hashlib.sha256(self._canonical_json(candidate)).hexdigest()
        candidate["checksum"] = {"algorithm": "sha256", "value": checksum}
        self.contracts.validate("evidence-record.schema.json", candidate)
        self._validate_references(candidate)
        path = self._record_path(
            candidate["record_type"], candidate["record_id"], candidate["version"]
        )
        serialized = self._canonical_json(candidate, indent=2)
        try:
            self._write_once(path, serialized)
        except FileExistsError:
            existing = self.get_record(
                candidate["record_type"], candidate["record_id"], candidate["version"]
            )
            if existing != candidate:
                raise ImmutableEvidenceRecordError(
                    f"Evidence record {candidate['record_id']}@{candidate['version']} "
                    "already exists with different content."
                )
            return existing
        return candidate

    def get_record(self, record_type: str, record_id: str, version: str) -> dict[str, Any]:
        path = self._record_path(record_type, record_id, version)
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            self.contracts.validate("evidence-record.schema.json", record)
        except FileNotFoundError:
            raise
        except Exception as error:
            raise EvidenceRecordIntegrityError(
                f"Evidence record {record_id}@{version} is unreadable or invalid."
            ) from error
        if (
            record["record_type"] != record_type
            or record["record_id"] != record_id
            or record["version"] != version
        ):
            raise EvidenceRecordIntegrityError("Evidence record identity does not match its path.")
        payload = {key: value for key, value in record.items() if key != "checksum"}
        actual = hashlib.sha256(self._canonical_json(payload)).hexdigest()
        if actual != record["checksum"]["value"]:
            raise EvidenceRecordIntegrityError(
                f"Evidence record {record_id}@{version} failed checksum verification."
            )
        return record

    def _validate_references(self, record: dict[str, Any]) -> None:
        """Resolve typed evidence edges before committing a new record."""
        record_type = record["record_type"]
        if record_type == "acquisition":
            self.get_record(
                "source",
                record["source_ref"]["record_id"],
                record["source_ref"]["version"],
            )
        elif record_type == "observation":
            source_ref = record["source_ref"]
            acquisition_ref = record["acquisition_ref"]
            self.get_record("source", source_ref["record_id"], source_ref["version"])
            acquisition = self.get_record(
                "acquisition", acquisition_ref["record_id"], acquisition_ref["version"]
            )
            if acquisition["source_ref"] != source_ref:
                raise EvidenceRecordIntegrityError(
                    "Observation source does not match its acquisition's source."
                )
        elif record_type == "claim":
            for field in ("supporting_observation_refs", "contradicting_observation_refs"):
                for reference in record["payload"][field]:
                    self.get_record(
                        "observation", reference["record_id"], reference["version"]
                    )
        elif record_type == "assessment":
            for reference in record.get("links", []):
                self._resolve_untyped_reference(reference)
        elif record_type == "change_event":
            before = record["payload"]["before_ref"]
            after = record["payload"]["after_ref"]
            if before == after:
                raise EvidenceRecordIntegrityError(
                    "A change event must compare two distinct evidence records."
                )
            self._resolve_untyped_reference(before)
            self._resolve_untyped_reference(after)

    def _resolve_untyped_reference(self, reference: dict[str, str]) -> dict[str, Any]:
        matches = []
        for record_type in (
            "source", "acquisition", "observation", "claim", "assessment", "change_event"
        ):
            try:
                matches.append(
                    self.get_record(
                        record_type, reference["record_id"], reference["version"]
                    )
                )
            except FileNotFoundError:
                continue
        if len(matches) != 1:
            raise EvidenceRecordIntegrityError(
                f"Evidence reference {reference['record_id']}@{reference['version']} "
                f"resolved to {len(matches)} records; expected exactly one."
            )
        return matches[0]

    def list_records(self, record_type: str) -> list[dict[str, Any]]:
        if record_type not in {
            "source", "acquisition", "observation", "claim", "assessment", "change_event"
        }:
            raise ValueError(f"Unsupported evidence record type: {record_type!r}.")
        directory = self.root / record_type
        if not directory.is_dir():
            return []
        records = []
        for path in directory.rglob("*.json"):
            item = json.loads(path.read_text(encoding="utf-8"))
            records.append(
                self.get_record(record_type, item["record_id"], item["version"])
            )
        return sorted(records, key=lambda item: (item["record_id"], item["version"]))

    def _record_path(self, record_type: str, record_id: str, version: str) -> Path:
        if record_type not in {
            "source", "acquisition", "observation", "claim", "assessment", "change_event"
        }:
            raise ValueError(f"Unsupported evidence record type: {record_type!r}.")
        key = hashlib.sha256(f"{record_type}\0{record_id}\0{version}".encode()).hexdigest()
        return self.root / record_type / key[:2] / f"{key}.json"

    @staticmethod
    def _canonical_json(value: dict[str, Any], *, indent: int | None = None) -> bytes:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=None if indent else (",", ":"),
            indent=indent,
        ).encode("utf-8")

    @staticmethod
    def _write_once(path: Path, content: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(prefix=".evidence-", dir=path.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                raise
            path.chmod(0o444)
        finally:
            temporary.unlink(missing_ok=True)
