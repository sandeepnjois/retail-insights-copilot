"""Postgres connections: sync helpers for scripts, async pools for services."""

from __future__ import annotations

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.config import BE_ROOT, REPO_ROOT, settings

__all__ = ["BE_ROOT", "REPO_ROOT", "connect", "conninfo", "open_pool"]


def conninfo(role: str = "admin") -> str:
    return settings().pg_conninfo(role)


def connect(role: str = "admin", **kwargs) -> psycopg.Connection:
    """Sync connection (loaders / scripts)."""
    return psycopg.connect(conninfo(role), **kwargs)


async def open_pool(role: str = "admin", app: str = "retail-insights-copilot",
                    min_size: int = 1, max_size: int = 10, configure=None) -> AsyncConnectionPool:
    """Async pool with dict rows (services). Caller closes it on shutdown."""
    pool = AsyncConnectionPool(settings().pg_conninfo(role, app), min_size=min_size, max_size=max_size,
                               kwargs={"row_factory": dict_row, "autocommit": True}, configure=configure,
                               open=False)
    await pool.open(wait=True)
    return pool
