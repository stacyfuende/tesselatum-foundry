"""Private Supabase Storage adapter for immutable, content-addressed Foundry objects.

The bucket must be private and provisioned separately. The service-role key is
server-only; this adapter never creates buckets or changes their access policy.
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

_BUCKET = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class SupabaseObjectStoreError(RuntimeError):
    """A bounded request to private Supabase Storage failed."""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the Supabase service-role credential to a redirect host.
        return None


def _open_no_redirect(request: Request, timeout: float):
    return build_opener(_NoRedirectHandler()).open(request, timeout=timeout)


class SupabaseStorageObjectStore:
    """Immutable SHA-256 object store backed by a private Supabase Storage bucket."""

    provider = "supabase-storage"

    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        bucket: str,
        timeout: float = 30.0,
        max_object_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        parsed = urlsplit(supabase_url) if isinstance(supabase_url, str) else None
        if (
            parsed is None
            or parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Supabase URL must be a clean HTTPS origin.")
        if not isinstance(service_role_key, str) or len(service_role_key) < 32:
            raise ValueError("A server-side Supabase service-role key is required.")
        if not isinstance(bucket, str) or not _BUCKET.fullmatch(bucket):
            raise ValueError("A valid pre-provisioned Storage bucket name is required.")
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not 1 <= timeout <= 120:
            raise ValueError("Storage timeout must be between 1 and 120 seconds.")
        if not isinstance(max_object_bytes, int) or isinstance(max_object_bytes, bool) or not 1 <= max_object_bytes <= 256 * 1024 * 1024:
            raise ValueError("max_object_bytes must be between 1 byte and 256 MiB.")
        self._base = parsed.scheme + "://" + parsed.netloc
        self._key = service_role_key
        self.bucket = bucket
        self.timeout = float(timeout)
        self.max_object_bytes = max_object_bytes

    def assert_private_bucket(self) -> None:
        """Verify the configured bucket exists and is not publicly readable."""
        request = Request(
            self._base + "/storage/v1/bucket/" + quote(self.bucket, safe=""),
            method="GET",
            headers=self._headers() | {"Accept": "application/json"},
        )
        try:
            with _open_no_redirect(request, timeout=self.timeout) as response:
                payload = response.read(64 * 1024 + 1)
        except HTTPError as error:
            raise SupabaseObjectStoreError(
                f"Supabase Storage bucket verification failed with HTTP {error.code}."
            ) from None
        except (URLError, TimeoutError, OSError) as error:
            raise SupabaseObjectStoreError(
                f"Supabase Storage bucket verification failed ({type(error).__name__})."
            ) from None
        if len(payload) > 64 * 1024:
            raise SupabaseObjectStoreError("Supabase Storage bucket metadata exceeded its size limit.")
        try:
            bucket = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SupabaseObjectStoreError("Supabase Storage returned invalid bucket metadata.") from None
        if not isinstance(bucket, dict) or bucket.get("public") is not False:
            raise SupabaseObjectStoreError(
                "Configured Artifact bucket is not verified as private; refusing to start."
            )

    def put(self, content: bytes) -> str:
        if not isinstance(content, bytes):
            raise TypeError("Artifact content must be bytes.")
        if not content or len(content) > self.max_object_bytes:
            raise ValueError("Artifact object is empty or exceeds the configured size limit.")
        checksum = hashlib.sha256(content).hexdigest()
        key = f"sha256/{checksum[:2]}/{checksum}"
        request = Request(
            self._object_url(key),
            data=content,
            method="POST",
            headers=self._headers() | {
                "Content-Type": "application/octet-stream",
                "x-upsert": "false",
                "cache-control": "31536000",
            },
        )
        try:
            with _open_no_redirect(request, timeout=self.timeout) as response:
                response.read(4096)
            return key
        except HTTPError as error:
            if error.code not in {400, 409}:
                raise SupabaseObjectStoreError(
                    f"Supabase Storage object write failed with HTTP {error.code}."
                ) from None
            # A content-addressed key may already exist after a retry or a
            # prior successful write whose response was lost. Verify the bytes.
            try:
                existing = self.get(key)
            except SupabaseObjectStoreError:
                raise SupabaseObjectStoreError(
                    f"Supabase Storage rejected object creation with HTTP {error.code}; "
                    "existing object could not be verified."
                ) from None
            if hashlib.sha256(existing).hexdigest() != checksum or existing != content:
                raise SupabaseObjectStoreError(
                    "Existing content-addressed object does not match its SHA-256 identity."
                ) from None
            return key
        except (URLError, TimeoutError, OSError) as error:
            raise SupabaseObjectStoreError(
                f"Supabase Storage object write failed ({type(error).__name__})."
            ) from None

    def get(self, object_key: str) -> bytes:
        key = self._validate_key(object_key)
        request = Request(self._object_url(key), method="GET", headers=self._headers())
        try:
            with _open_no_redirect(request, timeout=self.timeout) as response:
                content = response.read(self.max_object_bytes + 1)
        except HTTPError as error:
            raise SupabaseObjectStoreError(
                f"Supabase Storage object read failed with HTTP {error.code}."
            ) from None
        except (URLError, TimeoutError, OSError) as error:
            raise SupabaseObjectStoreError(
                f"Supabase Storage object read failed ({type(error).__name__})."
            ) from None
        if len(content) > self.max_object_bytes:
            raise SupabaseObjectStoreError("Stored object exceeds the configured size limit.")
        return content

    def _headers(self) -> dict[str, str]:
        return {
            "apikey": self._key,
            "Authorization": "Bearer " + self._key,
            "Accept": "application/octet-stream",
        }

    def _object_url(self, key: str) -> str:
        return (
            self._base
            + "/storage/v1/object/"
            + quote(self.bucket, safe="")
            + "/"
            + quote(key, safe="/")
        )

    @staticmethod
    def _validate_key(value: str) -> str:
        if not isinstance(value, str) or not value.startswith("sha256/"):
            raise ValueError("Only content-addressed SHA-256 object keys are accepted.")
        parts = value.split("/")
        if (
            len(parts) != 3
            or not re.fullmatch(r"[0-9a-f]{2}", parts[1])
            or not re.fullmatch(r"[0-9a-f]{64}", parts[2])
            or parts[2][:2] != parts[1]
        ):
            raise ValueError("Artifact object key is invalid.")
        return value
