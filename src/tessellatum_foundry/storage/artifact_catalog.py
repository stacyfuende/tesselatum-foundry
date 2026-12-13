"""Tenant-scoped immutable Artifact catalog and object storage adapters.

The PostgreSQL catalog is the authorization boundary for metadata lookup.
Object bytes are addressed by content hash; callers must obtain a scoped
catalog record before reading them. The filesystem object store is for local
development only and is not a shared or durable production storage service.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from tessellatum_foundry.validation.contracts import ContractRegistry

from tessellatum_foundry.storage.artifacts import ArtifactIntegrityError


class ArtifactCatalogConflict(RuntimeError):
    """An immutable Artifact identity already exists with different metadata."""


class ArtifactObjectStore(Protocol):
    """Minimal immutable object interface; cloud adapters can implement this."""

    provider: str

    def put(self, content: bytes) -> str:
        """Persist bytes once and return a provider-relative immutable object key."""

    def get(self, object_key: str) -> bytes:
        """Read bytes by an opaque object key."""


class FileSystemArtifactObjectStore:
    """Local content-addressed byte store; not suitable for shared production use."""

    provider = "foundry-filesystem"

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, content: bytes) -> str:
        if not isinstance(content, bytes):
            raise TypeError("Artifact content must be bytes.")
        checksum = hashlib.sha256(content).hexdigest()
        key = f"sha256/{checksum[:2]}/{checksum}"
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(prefix=".artifact-", dir=path.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
                path.chmod(0o444)
            except FileExistsError:
                if hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
                    raise ArtifactIntegrityError("Content-addressed object is corrupted.")
        finally:
            temporary.unlink(missing_ok=True)
        return key

    def get(self, object_key: str) -> bytes:
        return self._path(object_key).read_bytes()

    def _path(self, object_key: str) -> Path:
        if not isinstance(object_key, str) or not object_key:
            raise ArtifactIntegrityError("Artifact object key is required.")
        relative = PurePosixPath(object_key)
        if relative.is_absolute() or ".." in relative.parts:
            raise ArtifactIntegrityError("Artifact object key escapes the store root.")
        path = (self.root / Path(*relative.parts)).resolve()
        if not path.is_relative_to(self.root):
            raise ArtifactIntegrityError("Artifact object path escapes the store root.")
        return path


class PostgresArtifactCatalog:
    """Append-only Artifact metadata catalog with mandatory tenant/project scope.

    The connection factory must return psycopg 3 connections configured with
    dict_row. Scope is always part of SQL predicates; Artifact IDs are not
    globally addressable through this repository.
    """

    def __init__(self, connection_factory, object_store: ArtifactObjectStore) -> None:
        if not callable(connection_factory):
            raise TypeError("connection_factory must be callable.")
        if not isinstance(getattr(object_store, "provider", None), str):
            raise TypeError("object_store must expose a provider name.")
        self._connect = connection_factory
        self.object_store = object_store

    def put(
        self,
        *,
        tenant_id: str,
        project_id: str,
        artifact_id: str,
        version: str,
        content: bytes,
        created_by: str,
        media_type: str,
        format_name: str | None = None,
        spatial: dict[str, Any] | None = None,
        rights: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        scope = self._scope(tenant_id, project_id)
        self._required(artifact_id, "artifact_id")
        self._required(version, "version")
        self._required(created_by, "created_by")
        self._required(media_type, "media_type", minimum=3)
        if not isinstance(content, bytes):
            raise TypeError("Artifact content must be bytes.")
        for name, value in (("spatial", spatial), ("rights", rights), ("metadata", metadata)):
            if value is not None and not isinstance(value, dict):
                raise TypeError(f"{name} must be an object.")
        metadata = metadata or {}
        checksum = hashlib.sha256(content).hexdigest()

        # Object writes are immutable and content-addressed. If the SQL
        # transaction fails, this can leave a harmless unreferenced object.
        object_key = self.object_store.put(content)
        with self._connect() as conn, conn.cursor() as cur:
            self._set_database_scope(cur, scope)
            cur.execute(
                """INSERT INTO foundry_artifacts (
                    tenant_id, project_id, artifact_id, version, created_by,
                    media_type, format, size_bytes, checksum_sha256,
                    storage_provider, object_key, spatial, rights, metadata
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s::jsonb, %s::jsonb, %s::jsonb
                )
                ON CONFLICT (tenant_id, project_id, artifact_id, version)
                DO NOTHING
                RETURNING *""",
                (
                    *scope, artifact_id, version, created_by, media_type,
                    format_name, len(content), checksum, self.object_store.provider,
                    object_key, self._json(spatial), self._json(rights),
                    self._json(metadata),
                ),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    """SELECT * FROM foundry_artifacts
                    WHERE tenant_id=%s AND project_id=%s
                    AND artifact_id=%s AND version=%s""",
                    (*scope, artifact_id, version),
                )
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError("Artifact catalog conflict could not be resolved.")
                existing = self._record(row)
                artifact = existing["artifact"]
                stable = (
                    artifact["created_by"] == created_by
                    and artifact["media_type"] == media_type
                    and artifact.get("format") == format_name
                    and artifact["size_bytes"] == len(content)
                    and artifact["checksum"]["value"] == checksum
                    and artifact.get("spatial") == spatial
                    and artifact.get("rights") == rights
                    and artifact.get("metadata", {}) == metadata
                    and artifact["storage"]["provider"] == self.object_store.provider
                    and artifact["storage"]["object_key"] == object_key
                )
                if not stable:
                    raise ArtifactCatalogConflict(
                        f"Artifact {artifact_id}@{version} already exists with different content or metadata."
                    )
                return existing
            return self._record(row)

    def get(
        self, *, tenant_id: str, project_id: str, artifact_id: str, version: str
    ) -> dict[str, Any]:
        scope = self._scope(tenant_id, project_id)
        self._required(artifact_id, "artifact_id")
        self._required(version, "version")
        with self._connect() as conn, conn.cursor() as cur:
            self._set_database_scope(cur, scope)
            cur.execute(
                """SELECT * FROM foundry_artifacts
                WHERE tenant_id=%s AND project_id=%s
                AND artifact_id=%s AND version=%s""",
                (*scope, artifact_id, version),
            )
            row = cur.fetchone()
        if row is None:
            raise FileNotFoundError("Artifact was not found in this tenant/project.")
        return self._record(row)

    def read_bytes(
        self, *, tenant_id: str, project_id: str, artifact_id: str, version: str
    ) -> bytes:
        record = self.get(
            tenant_id=tenant_id, project_id=project_id,
            artifact_id=artifact_id, version=version,
        )
        artifact = record["artifact"]
        content = self.object_store.get(artifact["storage"]["object_key"])
        actual = hashlib.sha256(content).hexdigest()
        if actual != artifact["checksum"]["value"] or len(content) != artifact["size_bytes"]:
            raise ArtifactIntegrityError(
                f"Artifact {artifact_id}@{version} failed checksum verification."
            )
        return content

    @staticmethod
    def _set_database_scope(cur: Any, scope: tuple[str, str]) -> None:
        """Bind RLS context to this transaction; it resets automatically at commit."""
        cur.execute(
            """SELECT
                set_config('foundry.tenant_id', %s, true),
                set_config('foundry.project_id', %s, true)""",
            scope,
        )

    @staticmethod
    def _scope(tenant_id: str, project_id: str) -> tuple[str, str]:
        PostgresArtifactCatalog._required(tenant_id, "tenant_id")
        PostgresArtifactCatalog._required(project_id, "project_id")
        return tenant_id, project_id

    @staticmethod
    def _required(value: str, name: str, *, minimum: int = 1) -> None:
        if not isinstance(value, str) or len(value.strip()) < minimum:
            raise ValueError(f"{name} is required.")

    @staticmethod
    def _json(value: dict[str, Any] | None) -> str:
        return "null" if value is None else json.dumps(
            value, ensure_ascii=False, allow_nan=False, sort_keys=True
        )

    @staticmethod
    def _record(row: dict[str, Any]) -> dict[str, Any]:
        artifact: dict[str, Any] = {
            "artifact_id": row["artifact_id"],
            "version": row["version"],
            "created_at": row["created_at"].isoformat(),
            "created_by": row["created_by"],
            "media_type": row["media_type"],
            "size_bytes": row["size_bytes"],
            "checksum": {"algorithm": "sha256", "value": row["checksum_sha256"].strip()},
            "storage": {
                "uri": "foundry-object://" + row["storage_provider"] + "/" + row["object_key"],
                "provider": row["storage_provider"],
                "object_key": row["object_key"],
            },
        }
        if row["format"] is not None:
            artifact["format"] = row["format"]
        for field in ("spatial", "rights"):
            if row[field] is not None:
                artifact[field] = row[field]
        if row["metadata"]:
            artifact["metadata"] = row["metadata"]
        return {
            "scope": {"tenant_id": row["tenant_id"], "project_id": row["project_id"]},
            "artifact": artifact,
        }


class TenantScopedArtifactStore:
    """ArtifactStore-compatible facade bound to one trusted tenant/project."""

    def __init__(self, catalog: PostgresArtifactCatalog, *, tenant_id: str,
                 project_id: str, contracts: ContractRegistry | None = None) -> None:
        if not all(
            callable(getattr(catalog, name, None))
            for name in ("put", "get", "read_bytes", "_scope")
        ):
            raise TypeError("A tenant-scoped Artifact catalog is required.")
        self.catalog = catalog
        self.tenant_id, self.project_id = catalog._scope(tenant_id, project_id)
        self.contracts = contracts or ContractRegistry()

    def put_bytes(self, *, artifact_id: str, version: str, content: bytes,
                  created_by: str, media_type: str, format_name: str,
                  spatial: dict[str, Any] | None = None,
                  rights: dict[str, Any] | None = None,
                  metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        record = self.catalog.put(
            tenant_id=self.tenant_id, project_id=self.project_id,
            artifact_id=artifact_id, version=version, content=content,
            created_by=created_by, media_type=media_type, format_name=format_name,
            spatial=spatial, rights=rights, metadata=metadata,
        )["artifact"]
        self.contracts.validate("artifact.schema.json", record)
        return record

    def get_artifact(self, artifact_id: str, version: str) -> dict[str, Any]:
        record = self.catalog.get(
            tenant_id=self.tenant_id, project_id=self.project_id,
            artifact_id=artifact_id, version=version,
        )["artifact"]
        self.contracts.validate("artifact.schema.json", record)
        return record

    def read_bytes(self, artifact: dict[str, Any]) -> bytes:
        if not isinstance(artifact, dict):
            raise TypeError("Artifact metadata must be an object.")
        artifact_id, version = artifact.get("artifact_id"), artifact.get("version")
        if not isinstance(artifact_id, str) or not isinstance(version, str):
            raise ValueError("Artifact ID and version are required.")
        canonical = self.get_artifact(artifact_id, version)
        if (artifact.get("checksum") != canonical.get("checksum")
                or artifact.get("storage") != canonical.get("storage")):
            raise ArtifactIntegrityError(
                "Artifact reference differs from the scoped immutable catalog record."
            )
        return self.catalog.read_bytes(
            tenant_id=self.tenant_id, project_id=self.project_id,
            artifact_id=artifact_id, version=version,
        )
