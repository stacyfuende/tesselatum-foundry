from __future__ import annotations

import pytest

from tessellatum_foundry.storage.artifact_catalog import FileSystemArtifactObjectStore
from tessellatum_foundry.storage.artifacts import ArtifactIntegrityError


def test_filesystem_object_store_is_content_addressed_and_idempotent(tmp_path):
    store = FileSystemArtifactObjectStore(tmp_path)
    first = store.put(b"immutable bytes")
    second = store.put(b"immutable bytes")

    assert first == second
    assert store.get(first) == b"immutable bytes"


@pytest.mark.parametrize("key", ["../outside", "/absolute/path", "sha256/../../outside"])
def test_filesystem_object_store_rejects_path_traversal(tmp_path, key):
    store = FileSystemArtifactObjectStore(tmp_path)
    with pytest.raises(ArtifactIntegrityError, match="escapes"):
        store.get(key)
