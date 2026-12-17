"""Tenant-bound PostgreSQL storage for immutable Geo-Cell and Recipe definitions."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from tessellatum_foundry.storage.artifacts import utc_timestamp
from tessellatum_foundry.storage.definitions import (
    DefinitionIntegrityError,
    DefinitionKind,
    ImmutableDefinitionError,
)
from tessellatum_foundry.validation.contracts import (
    ContractRegistry,
    ContractValidationError,
)


class PostgresDefinitionStore:
    """PostgreSQL-backed VersionedDefinitionStore bound to one tenant/project.

    The connection factory must return psycopg 3 connections configured with
    dict_row. Scope must come from a trusted application principal, never from
    caller-controlled request fields.
    """

    def __init__(
        self,
        connection_factory,
        *,
        tenant_id: str,
        project_id: str,
        contracts: ContractRegistry | None = None,
    ) -> None:
        if not callable(connection_factory):
            raise TypeError("connection_factory must be callable.")
        self._connect = connection_factory
        self.tenant_id, self.project_id = self._scope(tenant_id, project_id)
        self.contracts = contracts or ContractRegistry()

    @staticmethod
    def _scope(tenant_id: str, project_id: str) -> tuple[str, str]:
        for name, value in (("tenant_id", tenant_id), ("project_id", project_id)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required.")
        return tenant_id, project_id

    def _set_scope(self, cur: Any) -> None:
        cur.execute(
            """SELECT
                set_config('foundry.tenant_id', %s, true),
                set_config('foundry.project_id', %s, true)""",
            (self.tenant_id, self.project_id),
        )

    @staticmethod
    def _schema_name(kind: DefinitionKind) -> str:
        if kind == "cell":
            return "cell.schema.json"
        if kind == "recipe":
            return "recipe.schema.json"
        raise ValueError(f"Unsupported definition kind: {kind!r}.")

    @staticmethod
    def _identity(kind: DefinitionKind, definition: dict[str, Any]) -> str:
        if kind == "cell":
            return definition["cell_id"]
        if kind == "recipe":
            return definition["recipe_id"]
        raise ValueError(f"Unsupported definition kind: {kind!r}.")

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

    def put_cell(
        self, cell: dict[str, Any], *, created_by: str
    ) -> dict[str, Any]:
        return self.put("cell", cell, created_by=created_by)

    def put_recipe(
        self, recipe: dict[str, Any], *, created_by: str
    ) -> dict[str, Any]:
        return self.put("recipe", recipe, created_by=created_by)

    def put(
        self,
        kind: DefinitionKind,
        definition: dict[str, Any],
        *,
        created_by: str,
    ) -> dict[str, Any]:
        schema_name = self._schema_name(kind)
        self.contracts.validate(schema_name, definition)
        definition_id = self._identity(kind, definition)
        version = definition["version"]
        payload = {
            "kind": kind,
            "definition_ref": {
                "definition_id": definition_id,
                "version": version,
            },
            "created_at": utc_timestamp(),
            "created_by": created_by,
            "definition": definition,
        }
        checksum = hashlib.sha256(self._canonical_json(payload)).hexdigest()
        record = {
            **payload,
            "checksum": {"algorithm": "sha256", "value": checksum},
        }
        self.contracts.validate("definition-record.schema.json", record)
        serialized = self._canonical_json(record).decode("utf-8")

        with self._connect() as conn, conn.cursor() as cur:
            self._set_scope(cur)
            cur.execute(
                """INSERT INTO foundry_definitions (
                    tenant_id, project_id, kind, definition_id, version,
                    created_at, created_by, checksum_sha256, payload
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (tenant_id, project_id, kind, definition_id, version)
                DO NOTHING
                RETURNING payload""",
                (
                    self.tenant_id, self.project_id, kind, definition_id, version,
                    payload["created_at"], created_by, checksum, serialized,
                ),
            )
            row = cur.fetchone()
            if row is not None:
                return row["payload"]

            cur.execute(
                """SELECT payload FROM foundry_definitions
                WHERE tenant_id=%s AND project_id=%s AND kind=%s
                  AND definition_id=%s AND version=%s""",
                (self.tenant_id, self.project_id, kind, definition_id, version),
            )
            existing_row = cur.fetchone()
            if existing_row is None:
                raise RuntimeError("Definition conflict could not be resolved.")
            existing = existing_row["payload"]
            if (
                existing.get("definition") != definition
                or existing.get("created_by") != created_by
            ):
                raise ImmutableDefinitionError(
                    f"{kind} {definition_id}@{version} already exists "
                    "with different content or creator."
                )
            self._validate_record(kind, definition_id, version, existing)
            return existing

    def get_cell(self, cell_id: str, version: str) -> dict[str, Any]:
        return self.get("cell", cell_id, version)["definition"]

    def get_recipe(self, recipe_id: str, version: str) -> dict[str, Any]:
        return self.get("recipe", recipe_id, version)["definition"]

    def get(
        self, kind: DefinitionKind, definition_id: str, version: str
    ) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            self._set_scope(cur)
            cur.execute(
                """SELECT payload FROM foundry_definitions
                WHERE tenant_id=%s AND project_id=%s AND kind=%s
                  AND definition_id=%s AND version=%s""",
                (self.tenant_id, self.project_id, kind, definition_id, version),
            )
            row = cur.fetchone()
        if row is None:
            raise FileNotFoundError(
                f"{kind} {definition_id}@{version} was not found."
            )
        record = row["payload"]
        self._validate_record(kind, definition_id, version, record)
        return record

    def _validate_record(
        self,
        kind: DefinitionKind,
        definition_id: str,
        version: str,
        record: dict[str, Any],
    ) -> None:
        try:
            self.contracts.validate("definition-record.schema.json", record)
            self.contracts.validate(self._schema_name(kind), record["definition"])
        except ContractValidationError as error:
            raise DefinitionIntegrityError(
                f"Stored {kind} definition {definition_id}@{version} is invalid."
            ) from error
        if (
            record["kind"] != kind
            or self._identity(kind, record["definition"]) != definition_id
            or record["definition"]["version"] != version
            or record["definition_ref"]
            != {"definition_id": definition_id, "version": version}
        ):
            raise DefinitionIntegrityError(
                "Stored definition identity does not match its registry key."
            )
        integrity_payload = {
            key: record[key]
            for key in ("kind", "definition_ref", "created_at", "created_by", "definition")
        }
        checksum = hashlib.sha256(self._canonical_json(integrity_payload)).hexdigest()
        if checksum != record["checksum"]["value"]:
            raise DefinitionIntegrityError(
                f"{kind} {definition_id}@{version} failed checksum verification."
            )

    def list_records(self, kind: DefinitionKind) -> list[dict[str, Any]]:
        self._schema_name(kind)
        with self._connect() as conn, conn.cursor() as cur:
            self._set_scope(cur)
            cur.execute(
                """SELECT definition_id, version, payload
                FROM foundry_definitions
                WHERE tenant_id=%s AND project_id=%s AND kind=%s
                ORDER BY definition_id, version""",
                (self.tenant_id, self.project_id, kind),
            )
            rows = cur.fetchall()
        records = []
        for row in rows:
            record = row["payload"]
            self._validate_record(kind, row["definition_id"], row["version"], record)
            records.append(record)
        return records
