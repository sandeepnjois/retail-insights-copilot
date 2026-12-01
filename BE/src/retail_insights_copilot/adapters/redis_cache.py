"""Redis cache: Redis, Valkey, AWS ElastiCache / MemoryDB, Google Memorystore, Azure Cache for Redis (rediss:// URLs)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from functools import cached_property

from retail_insights_copilot.ports.cache import Cache

_DELETE_IF_EQUALS = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


class RedisCache(Cache):
    def __init__(self, url: str = "redis://localhost:6379/0"):
        self.url = url

    @cached_property
    def client(self):
        from redis.asyncio import Redis

        return Redis.from_url(self.url, decode_responses=True)

    async def get(self, key: str, *, refresh_ttl: int | None = None) -> str | None:
        if refresh_ttl:
            return await self.client.getex(key, ex=refresh_ttl)
        return await self.client.get(key)

    async def set(self, key: str, value: str, *, ttl: int | None = None) -> None:
        await self.client.set(key, value, ex=ttl or None)

    async def add(self, key: str, value: str, *, ttl: int) -> bool:
        return bool(await self.client.set(key, value, nx=True, ex=ttl))

    async def delete(self, *keys: str) -> int:
        return int(await self.client.delete(*keys)) if keys else 0

    async def delete_if_equals(self, key: str, value: str) -> bool:
        return bool(await self.client.eval(_DELETE_IF_EQUALS, 1, key, value))

    async def ttl(self, key: str) -> int | None:
        t = await self.client.ttl(key)
        return t if t >= 0 else None

    async def scan(self, pattern: str) -> AsyncIterator[str]:
        async for k in self.client.scan_iter(match=pattern):
            yield k

    async def ping(self) -> bool:
        try:
            return bool(await self.client.ping())
        except Exception:  # noqa: BLE001
            return False

    async def aclose(self) -> None:
        if "client" in self.__dict__:
            await self.client.aclose()
