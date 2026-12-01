"""Shared plumbing for our MCP servers (FastMCP over streamable HTTP).

Each server gets:
  * tracing: every tool call is an `mcp.<tool>` span in the caller's trace (context from `_meta`)
  * `meta`: the app database pool (KPI definitions, entitlements, uploads metadata)
  * the caller's UserScope, resolved from trusted headers on every tool call
Data access goes through the ports: infra().analytics (the client's data, row-scoped to the caller) and
infra().knowledge (SOPs), whichever adapters config/infrastructure.yaml selects.
"""

from __future__ import annotations

import datetime as dt
import json
import decimal
import logging
import re
import sys
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import uvicorn
from mcp.server.fastmcp import Context, FastMCP
from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot import observability as obs
from retail_insights_copilot.config import settings
from retail_insights_copilot.infrastructure import infra
from retail_insights_copilot.security.scope import (HDR_PERSONA, HDR_USER, InternalAuthMiddleware, UserScope,
                                                    resolve_scope)

log = logging.getLogger("mcp")

_COMMAND = re.compile(
    r"^\s*(?:to\s+)?(?:find|get|retrieve|fetch|pull|calculate|compute|show|list|query|select|determine|identify|"
    r"count|sum|aggregate|return|obtain|look\s+up|check|compare|analy[sz]e|display|measure)\b\s*(?:the\s+)?",
    re.I)


def result_title(purpose: str) -> str:
    """The title shown above a query's data card: a noun phrase, even when the model wrote a command
    ("Find highest weekly sales ..." -> "Highest weekly sales ...")."""
    t = " ".join(str(purpose or "").split()).rstrip(".")
    t = _COMMAND.sub("", t, count=1) or t
    return t[:1].upper() + t[1:] if t else "Query result"


@dataclass
class Pools:
    meta: AsyncConnectionPool


def make_lifespan():
    """In stateless HTTP mode FastMCP enters the lifespan once per request; the pool is the process-wide one from
    the composition root (opened on first use, not per request)."""
    @asynccontextmanager
    async def lifespan(_server: FastMCP):
        yield Pools(await infra().app_db())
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
                  "user.access_level": scope.access_level, "user.stores": ",".join(scope.stores)})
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


def serve(mcp: FastMCP, port: int) -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format=f"[{mcp.name}] %(levelname)s %(message)s")
    infra().start(f"mcp-{mcp.name}")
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


def new_server(name: str, instructions: str) -> FastMCP:
    return TracedFastMCP(name, instructions=instructions, lifespan=make_lifespan(),
                   stateless_http=True, json_response=True, log_level="WARNING",
                   host="127.0.0.1", port=0)


__all__ = ["Context", "Pools", "caller", "infra", "jsonable", "new_server", "pools", "serve", "settings"]
