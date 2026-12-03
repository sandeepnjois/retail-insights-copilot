"""Object storage for user uploads: any S3-compatible object storage (RustFS locally, MinIO, AWS S3).

Layout (one prefix per upload, so deleting an upload is one prefix delete):
    tenants/{tenant_id}/users/{user_id}/uploads/{upload_id}/original.{ext}
    tenants/{tenant_id}/users/{user_id}/uploads/{upload_id}/tables/{table}.parquet

boto3 is synchronous; the async helpers run it in a worker thread. Objects are immutable (an
upload never changes after it is written), so readers may cache them locally by key.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from functools import lru_cache
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from insights_copilot.config import settings

log = logging.getLogger("uploads.storage")
CACHE_DIR = Path(tempfile.gettempdir()) / "ric-upload-cache"


@lru_cache
def client():
    s = settings()
    return boto3.client("s3", endpoint_url=s.s3_endpoint or None, aws_access_key_id=s.s3_access_key,
                        aws_secret_access_key=s.s3_secret_key, region_name=s.s3_region,
                        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 3},
                                      connect_timeout=5, read_timeout=60))


def bucket() -> str:
    return settings().s3_bucket


def upload_prefix(tenant_id: str, user_id: str, upload_id: str) -> str:
    return f"tenants/{tenant_id}/users/{user_id}/uploads/{upload_id}/"


def ensure_bucket() -> None:
    c = client()
    try:
        c.head_bucket(Bucket=bucket())
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") not in ("404", "NoSuchBucket", "NotFound"):
            raise
        c.create_bucket(Bucket=bucket())
        log.info("created bucket %s", bucket())


def put_bytes(key: str, data: bytes, content_type: str, metadata: dict[str, str] | None = None) -> None:
    client().put_object(Bucket=bucket(), Key=key, Body=data, ContentType=content_type, Metadata=metadata or {})


def get_bytes(key: str) -> bytes:
    return client().get_object(Bucket=bucket(), Key=key)["Body"].read()


def open_stream(key: str):
    """(body stream, content length) for streaming a download through the API."""
    o = client().get_object(Bucket=bucket(), Key=key)
    return o["Body"], o.get("ContentLength")


def cached_path(key: str) -> Path:
    """Local copy of an (immutable) object, downloaded once per process host."""
    path = CACHE_DIR / key
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        client().download_file(bucket(), key, str(tmp))
        tmp.replace(path)
    return path


def delete_prefix(prefix: str) -> int:
    c, n = client(), 0
    for page in c.get_paginator("list_objects_v2").paginate(Bucket=bucket(), Prefix=prefix):
        keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if keys:
            c.delete_objects(Bucket=bucket(), Delete={"Objects": keys, "Quiet": True})
            n += len(keys)
    return n


def healthy() -> bool:
    try:
        client().head_bucket(Bucket=bucket())
        return True
    except Exception:  # noqa: BLE001
        return False


async def aput_bytes(key: str, data: bytes, content_type: str, metadata: dict[str, str] | None = None) -> None:
    await asyncio.to_thread(put_bytes, key, data, content_type, metadata)


async def adelete_prefix(prefix: str) -> int:
    return await asyncio.to_thread(delete_prefix, prefix)
