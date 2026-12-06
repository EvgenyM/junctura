"""
Thin wrapper around the `minio` client used by workers (extractor / transcriber)
and by Django (cache-presence checks). Initialised from env vars so Compose
can inject credentials without anyone having to think about defaults.

`stream` yields raw bytes suitable for piping into ffmpeg stdin — no local
file is ever materialised, which is why transcribers run with no tmpfs.
"""
from __future__ import annotations

import os
from typing import Iterator, Optional
from urllib.parse import urlparse

from minio import Minio


def _endpoint_and_secure(raw: str) -> tuple[str, bool]:
    """
    Accept either `host:port` or a full URL (`http://host:port`). The MinIO
    SDK wants the bare host:port plus a `secure` boolean.
    """
    if "://" in raw:
        parsed = urlparse(raw)
        host = parsed.netloc or parsed.path
        secure = parsed.scheme == "https"
    else:
        host = raw
        secure = False
    return host, secure


class MinioClient:
    def __init__(
        self,
        endpoint: Optional[str] = None,
        access_key: Optional[str] = None,
        secret_key: Optional[str] = None,
    ):
        endpoint = endpoint or os.environ.get("MINIO_ENDPOINT", "http://minio:9000")
        access_key = access_key or os.environ["MINIO_ROOT_USER"]
        secret_key = secret_key or os.environ["MINIO_ROOT_PASSWORD"]
        host, secure = _endpoint_and_secure(endpoint)
        self._client = Minio(host, access_key=access_key, secret_key=secret_key, secure=secure)

    def ensure_bucket(self, bucket: str) -> None:
        if not self._client.bucket_exists(bucket):
            self._client.make_bucket(bucket)

    def fput(
        self,
        bucket: str,
        key: str,
        local_path: str,
        content_type: Optional[str] = None,
    ) -> int:
        kwargs = {}
        if content_type:
            kwargs["content_type"] = content_type
        self._client.fput_object(bucket, key, local_path, **kwargs)
        size = self._client.stat_object(bucket, key).size
        return int(size or 0)

    def fget(self, bucket: str, key: str, local_path: str) -> None:
        self._client.fget_object(bucket, key, local_path)

    def stream(self, bucket: str, key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]:
        response = self._client.get_object(bucket, key)
        try:
            while True:
                chunk = response.read(chunk_size)
                if not chunk:
                    break
                yield chunk
        finally:
            response.close()
            response.release_conn()

    def stat(self, bucket: str, key: str) -> bool:
        try:
            self._client.stat_object(bucket, key)
            return True
        except Exception:
            return False

    def stat_size(self, bucket: str, key: str) -> Optional[int]:
        """Remote object size in bytes, or None if the object is missing."""
        try:
            return int(self._client.stat_object(bucket, key).size or 0)
        except Exception:
            return None

    def list_objects(self, bucket: str, prefix: str) -> Iterator[tuple[str, int]]:
        """Iterate (key, size_bytes) for every object under `prefix`. Empty if
        the bucket or prefix doesn't exist — callers shouldn't have to special-
        case first-run."""
        try:
            for obj in self._client.list_objects(bucket, prefix=prefix, recursive=True):
                yield obj.object_name, int(obj.size or 0)
        except Exception:
            return
