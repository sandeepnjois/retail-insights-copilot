"""Cache port contract (ports/cache.py), run against every cache adapter. A new adapter adds itself to `cache`."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from retail_insights_copilot.adapters.memory_cache import MemoryCache
from retail_insights_copilot.adapters.redis_cache import RedisCache
from retail_insights_copilot.ports.cache import Cache


@pytest.fixture(params=["memory", "redis"])
async def cache(request, infra_config):
    if request.param == "memory":
        c: Cache = MemoryCache()
    else:
        cfg = infra_config.ports.get("cache")
        url = cfg.options.get("url") if cfg and cfg.adapter == "redis" else "redis://localhost:6379/0"
        c = RedisCache(url)
        if not await c.ping():
            await c.aclose()
            pytest.skip(f"redis not reachable at {url} (make infra)")
    yield c
    await c.aclose()


@pytest.fixture
def key():
    return f"test:contract:{uuid.uuid4().hex}"


async def test_set_get_delete(cache, key):
    assert await cache.get(key) is None
    await cache.set(key, "v1", ttl=60)
    assert await cache.get(key) == "v1"
    assert await cache.delete(key, f"{key}:missing") == 1
    assert await cache.get(key) is None


async def test_ttl_and_sliding_expiry(cache, key):
    await cache.set(key, "v", ttl=100)
    assert 90 <= (await cache.ttl(key)) <= 100
    assert await cache.get(key, refresh_ttl=500) == "v"
    assert (await cache.ttl(key)) > 400
    await cache.set(f"{key}:forever", "v")
    assert await cache.ttl(f"{key}:forever") is None             # never expires
    assert await cache.ttl(f"{key}:missing") is None
    await cache.delete(key, f"{key}:forever")


async def test_expired_values_disappear(cache, key):
    await cache.set(key, "v", ttl=1)
    await asyncio.sleep(1.3)
    assert await cache.get(key) is None


async def test_add_is_atomic(cache, key):
    results = await asyncio.gather(*[cache.add(key, f"holder-{i}", ttl=30) for i in range(20)])
    assert results.count(True) == 1
    await cache.delete(key)


async def test_delete_if_equals_only_deletes_the_holders_value(cache, key):
    assert await cache.add(key, "mine", ttl=30)
    assert not await cache.delete_if_equals(key, "someone-else")
    assert await cache.get(key) == "mine"
    assert await cache.delete_if_equals(key, "mine")
    assert await cache.get(key) is None


async def test_scan_matches_glob_patterns(cache, key):
    for k in ("a:1:ctx", "a:2:ctx", "b:1:ctx"):
        await cache.set(f"{key}:{k}", "v", ttl=60)
    found = sorted([k async for k in cache.scan(f"{key}:a:*:ctx")])
    assert found == [f"{key}:a:1:ctx", f"{key}:a:2:ctx"]
    await cache.delete(*[f"{key}:{k}" for k in ("a:1:ctx", "a:2:ctx", "b:1:ctx")])
