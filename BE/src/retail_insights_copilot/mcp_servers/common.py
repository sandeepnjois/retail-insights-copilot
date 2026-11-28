"""Shared plumbing for our MCP servers (FastMCP over streamable HTTP).

Each server gets:
  * two Postgres pools - `meta` (admin: reads app.* metadata such as KPI definitions and
    entitlements) and `agent` (copilot_agent_ro: executes queries under RLS)
  * the caller's UserScope, resolved from trusted headers on every tool call
  * `scoped_query`: runs SQL in a READ ONLY transaction with the user's scope SET LOCAL
"""

from __future__ import annotations

import asyncio
import datetime as dt
import decimal
import logging
import sys
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import uvicorn
from mcp.server.fastmcp import Context, FastMCP
from pgvector.psycopg import register_vector_async
from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.config import settings
from retail_insights_copilot.db import open_pool
from retail_insights_copilot.security.scope import (HDR_PERSONA, HDR_USER, InternalAuthMiddleware, UserScope,
                                                    resolve_scope)

log = logging.getLogger("mcp")


@dataclass
class Pools:
    meta: AsyncConnectionPool
    agent: AsyncConnectionPool


_POOLS: dict[str, Pools] = {}
_POOL_LOCK = asyncio.Lock()


def make_lifespan(app_name: str, vector: bool = False):
    """In stateless HTTP mode FastMCP enters the lifespan once per request, so the pools are
    process-wide singletons created on first use (not per request)."""
    @asynccontextmanager
    async def lifespan(_server: FastMCP):
        async with _POOL_LOCK:
            if app_name not in _POOLS:
                meta = await open_pool("admin", f"{app_name}-meta", max_size=4)
                agent = await open_pool("agent", f"{app_name}-agent", max_size=8,
                                        configure=register_vector_async if vector else None)
                _POOLS[app_name] = Pools(meta, agent)
        yield _POOLS[app_name]
    return lifespan


def pools(ctx: Context) -> Pools:
    return ctx.request_context.lifespan_context


async def caller(ctx: Context) -> UserScope:
    """The end user on whose behalf this tool runs (identity set by the API, verified here)."""
    req = ctx.request_context.request
    user_id, persona = req.headers.get(HDR_USER), req.headers.get(HDR_PERSONA)
    if not user_id or not persona:
        raise PermissionError("Missing user context. Calls must come through the copilot API.")
    try:
        uuid.UUID(user_id)
    except ValueError as e:
        raise PermissionError("Invalid user id") from e
    return await resolve_scope(pools(ctx).meta, user_id, persona)


def jsonable(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    return v


async def scoped_query(pool: AsyncConnectionPool, scope: UserScope, sql_text: str,
                       params: dict | None = None, limit: int | None = None) -> tuple[list[str], list[dict], bool]:
    """Execute under RLS. Returns (columns, rows, truncated)."""
    async with pool.connection() as conn:
        async with conn.transaction():
            await conn.execute("SET TRANSACTION READ ONLY")
            await conn.execute(
                "SELECT set_config('app.allowed_stores', %s, true), set_config('app.access_level', %s, true),"
                " set_config('app.persona', %s, true), set_config('search_path', 'tenant, public', true)",
                (",".join(scope.stores), scope.access_level, scope.persona))
            cur = await conn.execute(sql_text, params) if params is not None else await conn.execute(sql_text)
            cols = [d.name for d in cur.description or []]
            rows = await (cur.fetchmany(limit + 1) if limit else cur.fetchall())
    truncated = bool(limit and len(rows) > limit)
    rows = rows[:limit] if limit else rows
    return cols, [jsonable(dict(r)) for r in rows], truncated


def serve(mcp: FastMCP, port: int) -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format=f"[{mcp.name}] %(levelname)s %(message)s")
    app = InternalAuthMiddleware(mcp.streamable_http_app())
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def new_server(name: str, instructions: str, vector: bool = False) -> FastMCP:
    return FastMCP(name, instructions=instructions, lifespan=make_lifespan(name, vector),
                   stateless_http=True, json_response=True, log_level="WARNING",
                   host="127.0.0.1", port=0)


__all__ = ["Context", "Pools", "caller", "jsonable", "new_server", "pools", "scoped_query", "serve", "settings"]
