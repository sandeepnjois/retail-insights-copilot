"""The tables of the analytics store (ports/analytics.py) agents may query, cached per process.

The catalog comes from the client's platform (table and column descriptions, keys, which tables are store-scoped);
the tenant-data MCP server adds the use case's SQL guidance on top. Agent SQL may only read these tables
(security/sql_guard.py).
"""

from __future__ import annotations

import asyncio
import time

from retail_insights_copilot.infrastructure import infra
from retail_insights_copilot.ports.analytics import TableInfo

CACHE_SECONDS = 300
_cache: tuple[float, list[TableInfo]] | None = None
_lock: asyncio.Lock | None = None


async def tables() -> list[TableInfo]:
    global _cache, _lock
    if _cache and _cache[0] > time.monotonic():
        return _cache[1]
    _lock = _lock or asyncio.Lock()
    async with _lock:
        if not (_cache and _cache[0] > time.monotonic()):
            _cache = (time.monotonic() + CACHE_SECONDS, await infra().analytics.catalog())
    return _cache[1]


async def table_names() -> set[str]:
    return {t["name"] for t in await tables()}


def invalidate() -> None:
    global _cache
    _cache = None
