"""S3 API object store: RustFS (local default), AWS S3, MinIO, Ceph RGW, Cloudflare R2, Backblaze B2, GCS interop.

Path-style addressing, so any S3-compatible server works behind a plain endpoint URL. Leave `endpoint` empty for
AWS S3 (and use an instance role by leaving the keys empty). boto3 is blocking; calls run in a worker thread.
"""

from __future__ import annotations

import asyncio
import logging
from functools import cached_property
from pathlib import Path

from retail_insights_copilot.ports.object_store import ObjectNotFound, ObjectStore, ObjectStream

log = logging.getLogger("adapters.s3")
_MISSING = ("404", "NoSuchKey", "NoSuchBucket", "NotFound")


class S3ObjectStore(ObjectStore):
    def __init__(self, bucket: str, endpoint: str = "", access_key: str = "", secret_key: str = "",
                 region: str = "us-east-1"):
        self.bucket, self.endpoint = bucket, endpoint or None
        self._access, self._secret, self._region = access_key or None, secret_key or None, region or None

    @property
    def container(self) -> str:
        return self.bucket

    @cached_property
    def client(self):
        import boto3
        from botocore.config import Config

        return boto3.client("s3", endpoint_url=self.endpoint, aws_access_key_id=self._access,
                            aws_secret_access_key=self._secret, region_name=self._region,
                            config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 3},
                                          connect_timeout=5, read_timeout=60))

    @staticmethod
    def _not_found(e: Exception) -> bool:
        from botocore.exceptions import ClientError

        return isinstance(e, ClientError) and e.response.get("Error", {}).get("Code") in _MISSING

    def _ensure(self) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except Exception as e:
            if not self._not_found(e):
                raise
            self.client.create_bucket(Bucket=self.bucket)
            log.info("created bucket %s", self.bucket)

    async def ensure_ready(self) -> None:
        await asyncio.to_thread(self._ensure)

    async def put(self, key: str, data: bytes, content_type: str, metadata: dict[str, str] | None = None) -> None:
        await asyncio.to_thread(self.client.put_object, Bucket=self.bucket, Key=key, Body=data,
                                ContentType=content_type, Metadata=metadata or {})

    def _get(self, key: str) -> bytes:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as e:
            if self._not_found(e):
                raise ObjectNotFound(key) from e
            raise

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(self._get, key)

    def _open(self, key: str) -> ObjectStream:
        try:
            o = self.client.get_object(Bucket=self.bucket, Key=key)
        except Exception as e:
            if self._not_found(e):
                raise ObjectNotFound(key) from e
            raise
        body = o["Body"]

        def chunks():
            try:
                yield from body.iter_chunks(chunk_size=256 * 1024)
            finally:
                body.close()

        return ObjectStream(chunks(), o.get("ContentLength"))

    async def open(self, key: str) -> ObjectStream:
        return await asyncio.to_thread(self._open, key)

    def _download(self, key: str, path: Path) -> None:
        try:
            self.client.download_file(self.bucket, key, str(path))
        except Exception as e:
            if self._not_found(e):
                raise ObjectNotFound(key) from e
            raise

    async def download(self, key: str, path: Path) -> None:
        await asyncio.to_thread(self._download, key, path)

    def _delete_prefix(self, prefix: str) -> int:
        n = 0
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if keys:
                self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": keys, "Quiet": True})
                n += len(keys)
        return n

    async def delete_prefix(self, prefix: str) -> int:
        return await asyncio.to_thread(self._delete_prefix, prefix)

    async def ping(self) -> bool:
        try:
            await asyncio.to_thread(self.client.head_bucket, Bucket=self.bucket)
            return True
        except Exception:  # noqa: BLE001
            return False
