"""Filesystem object store: objects as files under one folder (single-node deployments, tests, air-gapped pilots).

Each object is `<root>/<key>`; content type and metadata are kept in `<root>/<key>.meta.json`. Writes go to a
temporary file first and are renamed into place, so readers never see half an object. Keys may not escape the root.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path

from retail_insights_copilot.config import REPO_ROOT
from retail_insights_copilot.ports.object_store import ObjectNotFound, ObjectStore, ObjectStream

_META = ".meta.json"


class FileSystemObjectStore(ObjectStore):
    def __init__(self, root: str = "./.data/objects"):
        p = Path(root).expanduser()
        self.root = (p if p.is_absolute() else REPO_ROOT / p).resolve()

    @property
    def container(self) -> str:
        return str(self.root)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if path == self.root or self.root not in path.parents or key.endswith(_META):
            raise ValueError(f"invalid object key: {key!r}")
        return path

    async def ensure_ready(self) -> None:
        await asyncio.to_thread(self.root.mkdir, parents=True, exist_ok=True)

    def _put(self, key: str, data: bytes, content_type: str, metadata: dict[str, str] | None) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.part")
        tmp.write_bytes(data)
        tmp.replace(path)
        path.with_name(path.name + _META).write_text(json.dumps({"content_type": content_type,
                                                                 "metadata": metadata or {}}))

    async def put(self, key: str, data: bytes, content_type: str, metadata: dict[str, str] | None = None) -> None:
        await asyncio.to_thread(self._put, key, data, content_type, metadata)

    def _existing(self, key: str) -> Path:
        path = self._path(key)
        if not path.is_file():
            raise ObjectNotFound(key)
        return path

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(lambda: self._existing(key).read_bytes())

    async def open(self, key: str) -> ObjectStream:
        path = self._existing(key)

        def chunks():
            with path.open("rb") as f:
                while block := f.read(256 * 1024):
                    yield block

        return ObjectStream(chunks(), path.stat().st_size)

    async def download(self, key: str, path: Path) -> None:
        await asyncio.to_thread(shutil.copyfile, self._existing(key), path)

    def _delete_prefix(self, prefix: str) -> int:
        n = 0
        if not self.root.exists():
            return 0
        for p in sorted(self.root.rglob("*"), reverse=True):
            rel = p.relative_to(self.root).as_posix()
            if p.is_file() and rel.startswith(prefix):
                n += 0 if rel.endswith(_META) else 1
                p.unlink()
            elif p.is_dir() and rel.startswith(prefix.rstrip("/")) and not any(p.iterdir()):
                p.rmdir()
        return n

    async def delete_prefix(self, prefix: str) -> int:
        return await asyncio.to_thread(self._delete_prefix, prefix)

    async def ping(self) -> bool:
        return self.root.is_dir() and os.access(self.root, os.W_OK)
