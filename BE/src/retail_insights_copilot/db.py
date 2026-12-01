"""Postgres connections for the app database: sync for scripts, async pools for services.

Connection details come from config/infrastructure.yaml: `app_database` (role "admin": the schema owner the app
repositories use) and, for the Postgres provisioning scripts, `analytics_store` (role "agent": the least-privilege
role agent SQL runs as). Services get the shared app pool from infrastructure.infra().app_db().
"""

from __future__ import annotations

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.config import BE_ROOT, REPO_ROOT

__all__ = ["BE_ROOT", "REPO_ROOT", "connect", "conninfo", "open_pool"]


def conninfo(role: str = "admin", app: str = "retail-insights-copilot") -> str:
    from retail_insights_copilot.infrastructure import config

    cfg = config()
    o = cfg.app_database if role == "admin" else cfg.port("analytics_store").options
    return make_conninfo(host=o.get("host") or "localhost", port=int(o.get("port") or 5432),
                         dbname=o.get("database") or "", user=o.get("user") or "", password=o.get("password") or "",
                         application_name=app)


def connect(role: str = "admin", **kwargs) -> psycopg.Connection:
    """Sync connection (loaders / scripts)."""
    return psycopg.connect(conninfo(role), **kwargs)


async def open_pool(role: str = "admin", app: str = "retail-insights-copilot",
                    min_size: int = 1, max_size: int = 10, configure=None) -> AsyncConnectionPool:
    """Async pool with dict rows (services). Caller closes it on shutdown."""
    pool = AsyncConnectionPool(conninfo(role, app), min_size=min_size, max_size=max_size,
                               kwargs={"row_factory": dict_row, "autocommit": True}, configure=configure,
                               open=False)
    await pool.open(wait=True)
    return pool
