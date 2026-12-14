"""Storage adapters for immutable Artifacts, evidence and definitions."""

from .artifact_catalog import (
    ArtifactCatalogConflict,
    ArtifactObjectStore,
    FileSystemArtifactObjectStore,
    PostgresArtifactCatalog,
    TenantScopedArtifactStore,
)
from .supabase_object_store import SupabaseStorageObjectStore, SupabaseObjectStoreError
from .artifacts import (
    ArtifactIntegrityError,
    FileSystemArtifactStore,
    ImmutableArtifactError,
)
from .postgres_definitions import PostgresDefinitionStore
from .definitions import (
    DefinitionIntegrityError,
    ImmutableDefinitionError,
    VersionedDefinitionStore,
)
from .evidence import (
    EvidenceRecordIntegrityError,
    EvidenceRecordStore,
    ImmutableEvidenceRecordError,
)

__all__ = [
    "ArtifactCatalogConflict",
    "ArtifactIntegrityError",
    "ArtifactObjectStore",
    "DefinitionIntegrityError",
    "EvidenceRecordIntegrityError",
    "EvidenceRecordStore",
    "FileSystemArtifactObjectStore",
    "FileSystemArtifactStore",
    "ImmutableArtifactError",
    "ImmutableDefinitionError",
    "ImmutableEvidenceRecordError",
    "PostgresArtifactCatalog",
    "SupabaseObjectStoreError",
    "SupabaseStorageObjectStore",
    "PostgresDefinitionStore",
    "TenantScopedArtifactStore",
    "VersionedDefinitionStore",
]
