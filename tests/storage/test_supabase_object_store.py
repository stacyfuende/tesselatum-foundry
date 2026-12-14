from __future__ import annotations

import hashlib
from io import BytesIO
from urllib.error import HTTPError
from unittest.mock import patch

import pytest

from tessellatum_foundry.storage.supabase_object_store import (
    SupabaseObjectStoreError,
    SupabaseStorageObjectStore,
)


class Response:
    def __init__(self, content: bytes = b"") -> None:
        self.content = content

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size: int = -1) -> bytes:
        return self.content if size < 0 else self.content[:size]


def store(**overrides):
    return SupabaseStorageObjectStore(
        supabase_url="https://example.supabase.co",
        service_role_key="s" * 40,
        bucket="foundry-artifacts",
        **overrides,
    )


def test_put_uses_content_addressed_key_and_private_server_credentials():
    payload = b"immutable spatial artifact"
    expected = f"sha256/{hashlib.sha256(payload).hexdigest()[:2]}/{hashlib.sha256(payload).hexdigest()}"
    with patch(
        "tessellatum_foundry.storage.supabase_object_store._open_no_redirect",
        return_value=Response(),
    ) as request:
        assert store().put(payload) == expected
    outgoing = request.call_args.args[0]
    assert outgoing.full_url.endswith("/foundry-artifacts/" + expected)
    assert outgoing.get_method() == "POST"
    assert outgoing.get_header("X-upsert") == "false"
    assert outgoing.get_header("Authorization") == "Bearer " + "s" * 40


def test_put_replays_existing_identical_content_after_conflict():
    payload = b"existing immutable object"
    key = f"sha256/{hashlib.sha256(payload).hexdigest()[:2]}/{hashlib.sha256(payload).hexdigest()}"
    conflict = HTTPError("https://example.supabase.co/object", 409, "Conflict", {}, BytesIO())
    with patch(
        "tessellatum_foundry.storage.supabase_object_store._open_no_redirect",
        side_effect=[conflict, Response(payload)],
    ):
        assert store().put(payload) == key


def test_put_rejects_content_mismatch_at_existing_content_address():
    payload = b"requested object"
    conflict = HTTPError("https://example.supabase.co/object", 409, "Conflict", {}, BytesIO())
    with patch(
        "tessellatum_foundry.storage.supabase_object_store._open_no_redirect",
        side_effect=[conflict, Response(b"different object")],
    ):
        with pytest.raises(SupabaseObjectStoreError, match="does not match"):
            store().put(payload)


def test_get_rejects_non_content_addressed_or_traversal_keys():
    with pytest.raises(ValueError):
        store().get("../../secrets")
    with pytest.raises(ValueError):
        store().get("sha256/../" + "a" * 64)


def test_put_rejects_empty_and_oversized_objects():
    with pytest.raises(ValueError):
        store().put(b"")
    with pytest.raises(ValueError):
        store(max_object_bytes=3).put(b"four")


def test_bucket_must_be_verified_private_before_use():
    private = b'{"id":"foundry-artifacts","public":false}'
    with patch(
        "tessellatum_foundry.storage.supabase_object_store._open_no_redirect",
        return_value=Response(private),
    ) as request:
        store().assert_private_bucket()
    assert request.call_args.args[0].full_url.endswith("/storage/v1/bucket/foundry-artifacts")

    public = b'{"id":"foundry-artifacts","public":true}'
    with patch(
        "tessellatum_foundry.storage.supabase_object_store._open_no_redirect",
        return_value=Response(public),
    ):
        with pytest.raises(SupabaseObjectStoreError, match="not verified as private"):
            store().assert_private_bucket()


def test_configuration_requires_https_private_bucket_and_server_key():
    with pytest.raises(ValueError):
        SupabaseStorageObjectStore(
            supabase_url="https://example.supabase.co/storage",
            service_role_key="s" * 40,
            bucket="foundry-artifacts",
        )
    with pytest.raises(ValueError):
        SupabaseStorageObjectStore(
            supabase_url="http://example.supabase.co",
            service_role_key="s" * 40,
            bucket="foundry-artifacts",
        )
    with pytest.raises(ValueError):
        SupabaseStorageObjectStore(
            supabase_url="https://example.supabase.co",
            service_role_key="short",
            bucket="foundry-artifacts",
        )
