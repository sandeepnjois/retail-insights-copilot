"""Object store port contract (ports/object_store.py), run against every object store adapter."""

from __future__ import annotations

import uuid

import pytest

from retail_insights_copilot.adapters.local_files import FileSystemObjectStore
from retail_insights_copilot.adapters.s3 import S3ObjectStore
from retail_insights_copilot.ports.object_store import ObjectNotFound, ObjectStore


@pytest.fixture(params=["filesystem", "s3"])
async def store(request, tmp_path, infra_config):
    if request.param == "filesystem":
        s: ObjectStore = FileSystemObjectStore(str(tmp_path / "objects"))
    else:
        cfg = infra_config.ports.get("object_store")
        if not cfg or cfg.adapter != "s3":
            pytest.skip("object_store is not configured with s3")
        s = S3ObjectStore(**cfg.options)
        if not await s.ping():
            pytest.skip("S3 endpoint not reachable (make infra)")
    await s.ensure_ready()
    yield s


@pytest.fixture
def prefix():
    return f"tests/contract/{uuid.uuid4().hex}/"


async def test_put_get_open_download(store, prefix, tmp_path):
    key = f"{prefix}a/original.csv"
    await store.put(key, b"x,y\n1,2\n", "text/csv", {"sha256": "abc"})
    assert await store.get(key) == b"x,y\n1,2\n"
    obj = await store.open(key)
    assert b"".join(obj.chunks) == b"x,y\n1,2\n"
    assert obj.length in (None, 8)
    out = tmp_path / "copy.csv"
    await store.download(key, out)
    assert out.read_bytes() == b"x,y\n1,2\n"
    await store.delete_prefix(prefix)


async def test_missing_objects_raise_object_not_found(store, prefix, tmp_path):
    with pytest.raises(ObjectNotFound):
        await store.get(f"{prefix}nope")
    with pytest.raises(ObjectNotFound):
        await store.open(f"{prefix}nope")
    with pytest.raises(ObjectNotFound):
        await store.download(f"{prefix}nope", tmp_path / "x")


async def test_delete_prefix_removes_only_that_prefix(store, prefix):
    for k in ("u1/original.pdf", "u1/tables/t.parquet", "u2/original.pdf"):
        await store.put(f"{prefix}{k}", b"data", "application/octet-stream")
    assert await store.delete_prefix(f"{prefix}u1/") == 2
    with pytest.raises(ObjectNotFound):
        await store.get(f"{prefix}u1/original.pdf")
    assert await store.get(f"{prefix}u2/original.pdf") == b"data"
    await store.delete_prefix(prefix)


async def test_filesystem_keys_cannot_escape_the_root(tmp_path):
    s = FileSystemObjectStore(str(tmp_path / "root"))
    await s.ensure_ready()
    with pytest.raises(ValueError):
        await s.put("../outside.txt", b"x", "text/plain")
