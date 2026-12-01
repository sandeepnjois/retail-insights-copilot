"""In-process memory cache: for tests and single-process deployments (one API process, e.g. a pilot appliance).

The cache is per process. The API is its only user (conversation windows, session contexts, turn locks), so this is
correct with one API worker; with several workers or hosts use a shared cache (redis).
"""

from __future__ import annotations

import fnmatch
import time
from collections.abc import AsyncIterator

from retail_insights_copilot.ports.cache import Cache


class MemoryCache(Cache):
    def __init__(self, max_keys: int | str = 100_000):
        self._data: dict[str, tuple[str, float | None]] = {}       # key -> (value, expires at monotonic)
        self._max = int(max_keys)

    def _live(self, key: str) -> tuple[str, float | None] | None:
        item = self._data.get(key)
        if item and item[1] is not None and item[1] <= time.monotonic():
            del self._data[key]
            return None
        return item

    @staticmethod
    def _expiry(ttl: int | None) -> float | None:
        return time.monotonic() + ttl if ttl else None

    def _evict(self) -> None:
        if len(self._data) < self._max:
            return
        for k in [k for k in list(self._data) if self._live(k) is None]:
            self._data.pop(k, None)
        while len(self._data) >= self._max:              # oldest insertion first
            self._data.pop(next(iter(self._data)))

    # Every method below runs without an await between reading and writing, so on one event loop each is atomic.
    async def get(self, key: str, *, refresh_ttl: int | None = None) -> str | None:
        item = self._live(key)
        if item is None:
            return None
        if refresh_ttl:
            self._data[key] = (item[0], self._expiry(refresh_ttl))
        return item[0]

    async def set(self, key: str, value: str, *, ttl: int | None = None) -> None:
        self._evict()
        self._data[key] = (value, self._expiry(ttl))

    async def add(self, key: str, value: str, *, ttl: int) -> bool:
        if self._live(key) is not None:
            return False
        self._evict()
        self._data[key] = (value, self._expiry(ttl))
        return True

    async def delete(self, *keys: str) -> int:
        return sum(1 for k in keys if self._live(k) is not None and self._data.pop(k, None) is not None)

    async def delete_if_equals(self, key: str, value: str) -> bool:
        item = self._live(key)
        if item is None or item[0] != value:
            return False
        del self._data[key]
        return True

    async def ttl(self, key: str) -> int | None:
        item = self._live(key)
        if item is None or item[1] is None:
            return None
        return max(0, int(round(item[1] - time.monotonic())))

    async def scan(self, pattern: str) -> AsyncIterator[str]:
        for k in list(self._data):
            if fnmatch.fnmatchcase(k, pattern) and self._live(k) is not None:
                yield k

    async def ping(self) -> bool:
        return True
