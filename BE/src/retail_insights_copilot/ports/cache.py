"""Cache port: a small key-value store with expiry, for disposable hot state.

Used for the conversation context window and single-flight turn locks (chat/context_cache.py) and the per-user
session context (prompts/session.py). Everything in it can be rebuilt from the app database, so losing it costs
latency, never data.

Adapters: Redis (and anything that speaks its protocol: Valkey, ElastiCache, Memorystore, Azure Cache for Redis) and
an in-process memory cache (one API process: tests, single-node pilots). Kept deliberately minimal - plain string
values, TTLs, and two atomic operations for locks - so DynamoDB, Cosmos DB or Memcached adapters stay simple.

Contract:
  * Values are strings (callers serialise JSON). TTLs are in seconds; ttl=None means no expiry.
  * add() is atomic: of concurrent add()s for one key, exactly one returns True.
  * delete_if_equals() is atomic: it deletes only while the stored value is still `value` (releasing a lock that
    expired and was taken by someone else must not delete their lock).
  * scan() takes a glob pattern ("session:*:context") and may be slow; it is for admin operations, not hot paths.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator


class Cache(ABC):
    @abstractmethod
    async def get(self, key: str, *, refresh_ttl: int | None = None) -> str | None:
        """The value, or None. `refresh_ttl` resets the expiry on a hit (sliding expiry)."""

    @abstractmethod
    async def set(self, key: str, value: str, *, ttl: int | None = None) -> None: ...

    @abstractmethod
    async def add(self, key: str, value: str, *, ttl: int) -> bool:
        """Set only if the key is absent (atomic). True if it was set."""

    @abstractmethod
    async def delete(self, *keys: str) -> int: ...

    @abstractmethod
    async def delete_if_equals(self, key: str, value: str) -> bool:
        """Delete only if the key still holds `value` (atomic). True if deleted."""

    @abstractmethod
    async def ttl(self, key: str) -> int | None:
        """Seconds until expiry; None if the key is missing or never expires."""

    @abstractmethod
    def scan(self, pattern: str) -> AsyncIterator[str]:
        """Keys matching a glob pattern."""

    @abstractmethod
    async def ping(self) -> bool: ...

    async def aclose(self) -> None:
        return None
