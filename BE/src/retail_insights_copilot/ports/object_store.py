"""Object store port: user uploads (originals) and the Parquet tables derived from spreadsheets.

Adapters: S3 API (RustFS locally, AWS S3, MinIO, Ceph, Cloudflare R2, GCS interop) and the local filesystem
(single-node deployments, tests). Others: Azure Blob, GCS native.

Keys are '/'-separated paths (uploads/storage.py owns the layout). Objects are immutable once written, so callers may
cache them by key.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path


class ObjectNotFound(KeyError):
    """No object under that key."""


@dataclass
class ObjectStream:
    """An object's bytes in chunks (a blocking iterator; web frameworks run it in a worker thread)."""
    chunks: Iterator[bytes]
    length: int | None = None


class ObjectStore(ABC):
    @property
    @abstractmethod
    def container(self) -> str:
        """Where objects live (bucket / container / root folder), recorded with each upload."""

    @abstractmethod
    async def ensure_ready(self) -> None:
        """Create the container if it is missing (startup). Raises if the store is unreachable."""

    @abstractmethod
    async def put(self, key: str, data: bytes, content_type: str, metadata: dict[str, str] | None = None) -> None: ...

    @abstractmethod
    async def get(self, key: str) -> bytes:
        """Raises ObjectNotFound."""

    @abstractmethod
    async def open(self, key: str) -> ObjectStream:
        """Stream an object (downloads). Raises ObjectNotFound."""

    @abstractmethod
    async def download(self, key: str, path: Path) -> None:
        """Write the object to a local file (DuckDB reads Parquet from disk). Raises ObjectNotFound."""

    @abstractmethod
    async def delete_prefix(self, prefix: str) -> int:
        """Delete every object whose key starts with `prefix`; returns how many."""

    @abstractmethod
    async def ping(self) -> bool: ...

    async def aclose(self) -> None:
        return None
