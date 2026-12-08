"""Shared plumbing for our MCP servers (FastMCP over streamable HTTP).

Each server gets:
  * tracing: every tool call is an `mcp.<tool>` span in the caller's trace (context from `_meta`)
  * two Postgres pools - `meta` (admin: reads app.* metadata such as KPI definitions and
    entitlements) and `agent` (copilot_agent_ro: executes queries under RLS)
  * the caller's UserScope, resolved from trusted headers on every tool call
  * `scoped_query`: runs SQL in a READ ONLY transaction with the user's scope SET LOCAL
"""

from __future__ import annotations

import asyncio
import datetime as dt
import decimal
import json
import logging
import re
import sys
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import uvicorn
from mcp.server.fastmcp import Context, FastMCP
from pgvector.psycopg import register_vector_async
from psycopg_pool import AsyncConnectionPool

from insights_copilot import observability as obs
from insights_copilot.config import settings
from insights_copilot.db import open_pool
from insights_copilot.security.scope import (
    HDR_PERSONA,
    HDR_USER,
    InternalAuthMiddleware,
    UserScope,
    resolve_scope,
)

log = logging.getLogger("mcp")

_COMMAND = re.compile(
    r"^\s*(?:to\s+)?(?:find|get|retrieve|fetch|pull|calculate|compute|show|list|query|select|determine|identify|"
    r"count|sum|aggregate|return|obtain|look\s+up|check|compare|analy[sz]e|display|measure)\b\s*(?:the\s+)?",
    re.IGNORECASE)


def result_title(purpose: str) -> str:
    """The title shown above a query's data card: a noun phrase, even when the model wrote a command
    ("Find highest weekly sales ..." -> "Highest weekly sales ...")."""
    t = " ".join(str(purpose or "").split()).rstrip(".")
    t = _COMMAND.sub("", t, count=1) or t
    return t[:1].upper() + t[1:] if t else "Query result"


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
    scope = await resolve_scope(pools(ctx).meta, user_id, persona)
    obs.annotate({"user.username": scope.username, "user.persona": scope.persona,
                  "user.access_level": scope.access_level, "user.scope": ",".join(scope.scope_ids)})
    return scope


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
                "SELECT set_config('app.allowed_scope', %s, true), set_config('app.access_level', %s, true),"
                " set_config('app.persona', %s, true), set_config('search_path', 'tenant, public', true)",
                (",".join(scope.scope_ids), scope.access_level, scope.persona))
            cur = await conn.execute(sql_text, params) if params is not None else await conn.execute(sql_text)
            cols = [d.name for d in cur.description or []]
            rows = await (cur.fetchmany(limit + 1) if limit else cur.fetchall())
    truncated = bool(limit and len(rows) > limit)
    rows = rows[:limit] if limit else rows
    return cols, [jsonable(dict(r)) for r in rows], truncated


def serve(mcp: FastMCP, port: int) -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format=f"[{mcp.name}] %(levelname)s %(message)s")
    obs.init_tracing(f"mcp-{mcp.name}")
    app = InternalAuthMiddleware(mcp.streamable_http_app())
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def _tool_output(result: Any) -> Any:
    """FastMCP returns (content, structured) for structured tools, else a list of content blocks."""
    if isinstance(result, tuple) and len(result) == 2:
        return result[1] if result[1] is not None else _tool_output(result[0])
    if isinstance(result, dict):
        return result
    texts = [getattr(c, "text", str(c)) for c in result or []]
    if len(texts) == 1:                 # our tools return one JSON document
        try:
            return json.loads(texts[0])
        except ValueError:
            return texts[0]
    return texts


class TracedFastMCP(FastMCP):
    """FastMCP whose tool calls join the caller's trace. The A2A agent puts the W3C `traceparent`
    in the request's `_meta` (the MCP convention for trace context)."""

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        meta = self.get_context().request_context.meta
        carrier = meta.model_dump(exclude_none=True) if meta is not None else None
        with obs.continue_trace(carrier, f"mcp.{name}", "TOOL", inputs=arguments,
                                attributes={"mcp.server": self.name, "mcp.tool": name}) as sp:
            result = await super().call_tool(name, arguments)
            sp.set_outputs(_tool_output(result))
            return result


def describe(fn):
    """Decorator under @mcp.tool(): fill the use case's words into a tool's description (`{units}`, `{period}`,
    `{example:kpi_code}`, ...) so the LLM reads this tenant's terms while the code names none."""
    fn.__doc__ = profile_text(fn.__doc__ or "")
    return fn


def profile_text(text: str) -> str:
    """`{unit}`/`{units}`/`{period}`/... from the binding, `{example:<key>}` from binding.data.examples."""
    from insights_copilot.usecase import usecase
    return usecase().describe(text)


def new_server(name: str, instructions: str, vector: bool = False) -> FastMCP:
    return TracedFastMCP(name, instructions=instructions, lifespan=make_lifespan(name, vector),
                   stateless_http=True, json_response=True, log_level="WARNING",
                   host="127.0.0.1", port=0)


__all__ = ["Context", "Pools", "caller", "column_units", "describe", "jsonable", "new_server", "pools", "profile_text",
           "scoped_query", "serve", "settings"]


UNIT_SUFFIXES = {"bps": "basis points (1 bp = 0.01 percentage points); report as bps, never convert",
                 "pct": "percent", "pp": "percentage points", "usd": "US dollars", "eur": "euros", "gbp": "pounds",
                 "units": "units", "days": "days", "hours": "hours", "count": "count"}


def column_units(columns: list[str]) -> dict[str, str]:
    """Units of result columns from the naming convention <name>_<unit> (variance_bps, margin_pct, cost_usd), so
    the model reports each value in its own unit instead of converting it."""
    out = {}
    for c in columns:
        suffix = str(c).lower().rsplit("_", 1)[-1] if "_" in str(c) else ""
        if suffix in UNIT_SUFFIXES:
            out[c] = UNIT_SUFFIXES[suffix]
    return out

