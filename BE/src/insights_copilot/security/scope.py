"""Who is asking, and what may they see.

Trust chain:  API (authenticates the user) -> A2A agent -> MCP server
  * Every hop presents `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>`.
  * The user's identity travels as X-User-Id / X-Persona headers set by the API, never by an LLM.
  * MCP servers resolve the user's data scope (the scope unit ids in app.user_data_access) themselves (the LLM
    cannot widen its own scope), then hand that scope to Postgres RLS (app.allowed_scope).
"""

from __future__ import annotations

import hmac
import time
from dataclasses import asdict, dataclass

from psycopg_pool import AsyncConnectionPool
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from insights_copilot.config import settings
from insights_copilot.usecase import usecase

HDR_USER, HDR_PERSONA, HDR_CONV, HDR_MSG = "x-user-id", "x-persona", "x-conversation-id", "x-message-id"


@dataclass(frozen=True)
class UserScope:
    user_id: str
    username: str
    display_name: str
    persona: str
    access_level: str          # the persona's data scope level (opaque here; the pack's RLS policies may read it)
    group_id: str              # the scope group the units belong to, if any
    scope_ids: tuple[str, ...]  # scope unit ids the user may see

    def to_dict(self) -> dict:
        d = asdict(self)
        d["scope_ids"] = list(self.scope_ids)
        return d


def internal_headers(user_id: str, persona: str, conversation_id: str = "", message_id: str = "") -> dict[str, str]:
    return {"Authorization": f"Bearer {settings().internal_token}", HDR_USER: user_id, HDR_PERSONA: persona,
            HDR_CONV: conversation_id, HDR_MSG: message_id}


class InternalAuthMiddleware:
    """Reject service calls without the internal bearer token. `public_paths` stay open
    (A2A agent cards are discoverable by design)."""

    def __init__(self, app: ASGIApp, public_paths: tuple[str, ...] = ()):
        self.app, self.public_paths = app, public_paths
        token = settings().internal_token
        if not token:
            raise RuntimeError("INTERNAL_SERVICE_TOKEN is not set")
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] not in self.public_paths:
            auth = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(auth, self.expected):
                await JSONResponse({"error": "unauthorized service call"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


_CACHE: dict[tuple[str, str], tuple[float, UserScope]] = {}


async def resolve_scope(pool: AsyncConnectionPool, user_id: str, persona: str, ttl: float = 60) -> UserScope:
    """Authoritative scope from the app schema. Raises PermissionError if the user doesn't hold the persona.
    The app schema's scope column names come from the use-case pack (binding.app_db)."""
    hit = _CACHE.get((user_id, persona))
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    cols = usecase().app_columns
    async with pool.connection() as conn:
        row = await (await conn.execute(f"""
            SELECT u.user_id::text, u.username, u.display_name, p.persona_code,
                   max(a.access_level) AS access_level, max(a.{cols.group}) AS group_id,
                   array_agg(a.{cols.scope} ORDER BY a.{cols.scope}) FILTER (WHERE a.{cols.scope} IS NOT NULL) AS scope_ids
            FROM app.users u
            JOIN app.user_personas up ON up.user_id = u.user_id
            JOIN app.personas p ON p.persona_id = up.persona_id AND p.persona_code = %s
            LEFT JOIN app.user_data_access a ON a.user_id = u.user_id
                 AND current_date BETWEEN a.valid_from AND COALESCE(a.valid_to, 'infinity')
            WHERE u.user_id = %s AND u.is_active
            GROUP BY 1, 2, 3, 4""", (persona, user_id))).fetchone()
    if not row:
        raise PermissionError(f"user {user_id} does not hold persona {persona!r}")
    scope = UserScope(row["user_id"], row["username"], row["display_name"], row["persona_code"],
                      row["access_level"] or "", row["group_id"] or "", tuple(row["scope_ids"] or ()))
    _CACHE[(user_id, persona)] = (time.monotonic(), scope)
    return scope


# ---------------------------------------------------------------------------------------------------------------------
# Scope units in the tenant schema (the table / columns come from the use-case pack's binding.scope)
# ---------------------------------------------------------------------------------------------------------------------
async def all_scope_ids(conn, schema: str = "tenant") -> list[str]:
    """Every scope unit id of the tenant (admin test runs, SQL checks)."""
    s = usecase().scope
    rows = await (await conn.execute(f"SELECT {s.id}::text AS id FROM {schema}.{s.table} ORDER BY 1")).fetchall()
    return [r["id"] for r in rows]


async def scope_items(conn, ids: list[str] | None = None, schema: str = "tenant") -> list[dict]:
    """Scope units as generic items {id, name, group_id, group_name, attrs} (all of them when ids is None),
    in id order. Ids without a row in the tenant are left out."""
    from insights_copilot.usecase import scope_item
    s = usecase().scope
    if ids is None:
        rows = await (await conn.execute(s.query(schema, where_ids=False))).fetchall()
    else:
        rows = await (await conn.execute(s.query(schema), (list(ids),))).fetchall()
    return [scope_item(dict(r)) for r in rows]
