"""Conversation continuity: a hot window in the cache over the durable message tree in the app database.

The pattern used by large chat products:
  * The app database (app.messages) is the source of truth; the cache (ports/cache.py: Redis, or in-process) is
    disposable.
  * Write-through: every completed message is written to the database first, then appended to the cached window.
  * Bounded window: the cache keeps only the last N messages of the active branch (default 5).
  * Sliding TTL: every read or write refreshes the expiry (default 5h). Idle conversations fall
    out of memory on their own.
  * Read-through on a miss: if the key expired (or was evicted), rebuild the window from the database
    (app.get_thread) and repopulate the cache.
  * Coherence check: the cache records the leaf message it ends at. If the new message's parent is
    not that leaf (user edited a message, regenerated, switched branch, or another device wrote),
    the cached window is stale, so rebuild it.
  * Single-flight per conversation: a short lock in the cache stops two generations racing on one thread. Window
    writes happen inside a turn, under that lock, so a read-modify-write of the window can't interleave.

Keys:
  conv:{id}:window  JSON  {leaf, persona, built_at, source, messages: [{id, role, text, sources?}, ...]}: the last N
                          messages, oldest first. Assistant messages carry `sources`: the data results and SOP / file
                          passages the answer was built from (see message_sources), so a follow-up can be answered
                          from them. One value, so any key-value cache stores it atomically.
  conv:{id}:lock    STR   holder id of an in-flight turn (short TTL)

The system prompt is not part of the window: it is rendered on every turn from the prompt registry
and the user's session context (prompts/session.py).
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass

from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.config import settings
from retail_insights_copilot.ports.cache import Cache


@dataclass
class ContextWindow:
    persona: str
    messages: list[dict]       # previous messages, oldest first: {id, role, text, sources?}
    source: str                # cache | rehydrated:miss | rehydrated:stale
    leaf: str


SOURCES_PER_MESSAGE = 8
ROWS_PER_SOURCE = 100


def message_text(content: list[dict]) -> str:
    return "\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()


def message_sources(citations) -> list[dict]:
    """What an answer was built from, kept with it in the window: its sources with their data rows (capped)
    and SOP / file excerpts. Takes citation blocks (`type: citation`) or the orchestrator's citation dicts."""
    out = []
    cites = [c for c in citations if c.get("type", "citation") == "citation" and c.get("id")]
    if len(cites) > SOURCES_PER_MESSAGE:          # keep the ones the answer cites
        cites = [c for c in cites if c.get("cited") is not False] or cites
    for c in cites:
        res = c.get("result") or {}
        item = {k: v for k, v in c.items() if k not in ("type", "cited", "result")}
        if res.get("rows"):
            item["result"] = {"columns": res.get("columns", []), "rows": res["rows"][:ROWS_PER_SOURCE],
                              "truncated": bool(res.get("truncated")) or len(res["rows"]) > ROWS_PER_SOURCE}
        out.append(item)
    return out[:SOURCES_PER_MESSAGE]


def window_entry(message_id: str, role: str, content: list[dict]) -> dict:
    entry = {"id": message_id, "role": role, "text": message_text(content)}
    if role == "assistant" and (sources := message_sources(content)):
        entry["sources"] = sources
    return entry


class ConversationContext:
    def __init__(self, cache: Cache, pool: AsyncConnectionPool):
        self.cache, self.pool = cache, pool
        s = settings()
        self.n, self.ttl = s.chat_context_messages, s.chat_context_ttl_seconds

    @staticmethod
    def _keys(cid: str) -> tuple[str, str]:
        return f"conv:{cid}:window", f"conv:{cid}:lock"

    async def _read(self, cid: str, refresh: bool = True) -> dict | None:
        raw = await self.cache.get(self._keys(cid)[0], refresh_ttl=self.ttl if refresh else None)   # sliding TTL
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None

    async def _write(self, cid: str, window: dict) -> None:
        await self.cache.set(self._keys(cid)[0], json.dumps(window), ttl=self.ttl)

    # -- read ---------------------------------------------------------------------------
    async def load(self, conversation_id: str, expected_leaf: str) -> ContextWindow:
        w = await self._read(conversation_id)
        if w and w.get("leaf") == expected_leaf:
            return ContextWindow(w.get("persona", ""), w.get("messages") or [], "cache", expected_leaf)
        return await self.rehydrate(conversation_id, expected_leaf, "rehydrated:stale" if w else "rehydrated:miss")

    async def rehydrate(self, conversation_id: str, leaf: str, reason: str) -> ContextWindow:
        """Rebuild the window from the database: the active branch ending at `leaf`, last N complete messages."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT t.message_id::text AS id, t.role, t.content, t.status
                FROM app.get_thread(%s, %s) t ORDER BY t.depth""", (conversation_id, leaf))).fetchall()
            persona = await (await conn.execute("""
                SELECT p.persona_code FROM app.conversations c JOIN app.personas p USING (persona_id)
                WHERE c.conversation_id = %s""", (conversation_id,))).fetchone()
        if not rows:
            raise LookupError(f"conversation {conversation_id} has no thread ending at {leaf}")
        window = [window_entry(r["id"], r["role"], r["content"])
                  for r in rows[1:] if r["status"] == "complete" and r["role"] in ("user", "assistant")]
        window = [w for w in window if w["text"]][-self.n:]
        code = persona["persona_code"] if persona else ""
        await self._write(conversation_id, {"leaf": leaf, "persona": code, "built_at": int(time.time()),
                                            "source": reason, "messages": window})
        return ContextWindow(code, window, reason, leaf)

    # -- write --------------------------------------------------------------------------
    async def append(self, conversation_id: str, message: dict, new_leaf: str) -> None:
        """Write-through after the database commit. Keeps the last N, moves the leaf, refreshes the TTL."""
        w = await self._read(conversation_id, refresh=False)
        if w is None:
            return       # nothing cached (expired); the next load rehydrates from the database
        w["messages"] = [*(w.get("messages") or []), message][-self.n:]
        w["leaf"] = new_leaf
        await self._write(conversation_id, w)

    async def invalidate(self, conversation_id: str) -> None:
        await self.cache.delete(self._keys(conversation_id)[0])

    # -- single-flight -------------------------------------------------------------------
    async def acquire(self, conversation_id: str, seconds: int = 300) -> str | None:
        token = uuid.uuid4().hex
        return token if await self.cache.add(self._keys(conversation_id)[1], token, ttl=seconds) else None

    async def release(self, conversation_id: str, token: str) -> None:
        await self.cache.delete_if_equals(self._keys(conversation_id)[1], token)

    async def inspect(self, conversation_id: str) -> dict:
        w = await self._read(conversation_id, refresh=False)
        meta = {k: v for k, v in (w or {}).items() if k != "messages"}
        return {"cached": w is not None, "meta": meta, "messages": (w or {}).get("messages") or [],
                "ttl_seconds": await self.cache.ttl(self._keys(conversation_id)[0])}
