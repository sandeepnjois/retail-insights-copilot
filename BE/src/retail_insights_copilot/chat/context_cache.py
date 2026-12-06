"""Conversation continuity: a Redis hot window over the durable message tree in Postgres.

The pattern used by large chat products:
  * Postgres (app.messages) is the source of truth; Redis is a disposable cache.
  * Write-through: every completed message is written to Postgres first, then appended to Redis.
  * Bounded window: Redis keeps only the last N messages of the active branch (default 5).
  * Sliding TTL: every read or write refreshes the expiry (default 5h). Idle conversations fall
    out of memory on their own.
  * Read-through on a miss: if the key expired (or was evicted), rebuild the window from Postgres
    (app.get_thread) and repopulate Redis.
  * Coherence check: the cache records the leaf message it ends at. If the new message's parent is
    not that leaf (user edited a message, regenerated, switched branch, or another device wrote),
    the cached window is stale, so rebuild it.
  * Single-flight per conversation: a short Redis lock stops two generations racing on one thread.

Keys (all expire together):
  conv:{id}:ctx   LIST  JSON messages {id, role, text, sources?}, oldest first, at most N.
                        Assistant messages carry `sources`: the data results and SOP / file passages the answer
                        was built from (see message_sources), so a follow-up can be answered from them.
  conv:{id}:meta  HASH  leaf, persona, built_at, source
  conv:{id}:lock  STR   holder id of an in-flight turn (short TTL)
  conv:{id}:stop  STR   the user asked to stop the in-flight turn (short TTL; the API process running the turn
                        watches it, so Stop works whichever API worker receives it)
  conv:{id}:steer LIST  notes the user sent to steer the in-flight turn, oldest first (short TTL; taken by the API
                        process running the turn, like the stop flag)

A stopped answer (status `cancelled`) stays in the window with STOPPED_NOTE appended, so the next question knows
the earlier one was not fully answered.

The system prompt is not part of the window: it is rendered on every turn from the prompt registry
and the user's session context (prompts/session.py).
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass

from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from retail_insights_copilot.config import settings
from retail_insights_copilot.typography import scrub

RELEASE_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end
"""


@dataclass
class ContextWindow:
    persona: str
    messages: list[dict]       # previous messages, oldest first: {id, role, text, sources?}
    source: str                # cache | rehydrated:miss | rehydrated:stale
    leaf: str


STOPPED_NOTE = "[The user stopped this answer before it was finished.]"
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
        # the window keeps what the model needs to reuse a source (a diagnosis keeps its node table, not the diagram)
        item = {k: v for k, v in c.items() if k not in ("type", "cited", "result", "tree", "queries")}
        if res.get("rows"):
            item["result"] = {"columns": res.get("columns", []), "rows": res["rows"][:ROWS_PER_SOURCE],
                              "truncated": bool(res.get("truncated")) or len(res["rows"]) > ROWS_PER_SOURCE}
        out.append(item)
    return out[:SOURCES_PER_MESSAGE]


def stopped_text(text: str) -> str:
    return f"{text}\n\n{STOPPED_NOTE}" if text else STOPPED_NOTE


def window_entry(message_id: str, role: str, content: list[dict], status: str = "complete") -> dict:
    text = message_text(content)
    entry = {"id": message_id, "role": role, "text": stopped_text(text) if status == "cancelled" else text}
    if role == "assistant" and (sources := message_sources(content)):
        entry["sources"] = sources
    return entry


class ConversationContext:
    def __init__(self, redis: Redis, pool: AsyncConnectionPool):
        self.redis, self.pool = redis, pool
        s = settings()
        self.n, self.ttl = s.chat_context_messages, s.chat_context_ttl_seconds

    @staticmethod
    def _keys(cid: str) -> tuple[str, str, str]:
        return f"conv:{cid}:ctx", f"conv:{cid}:meta", f"conv:{cid}:lock"

    # -- read ---------------------------------------------------------------------------
    async def load(self, conversation_id: str, expected_leaf: str) -> ContextWindow:
        ctx_k, meta_k, _ = self._keys(conversation_id)
        async with self.redis.pipeline(transaction=True) as p:
            p.hgetall(meta_k).lrange(ctx_k, 0, -1)
            meta, items = await p.execute()
        if meta and meta.get("leaf") == expected_leaf:
            async with self.redis.pipeline(transaction=True) as p:          # sliding TTL
                p.expire(ctx_k, self.ttl).expire(meta_k, self.ttl)
                await p.execute()
            return ContextWindow(meta.get("persona", ""), [json.loads(i) for i in items],
                                 "cache", expected_leaf)
        return await self.rehydrate(conversation_id, expected_leaf, "rehydrated:stale" if meta else "rehydrated:miss")

    async def rehydrate(self, conversation_id: str, leaf: str, reason: str) -> ContextWindow:
        """Rebuild the window from Postgres: the active branch ending at `leaf`, last N complete messages."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT t.message_id::text AS id, t.role, t.content, t.status
                FROM app.get_thread(%s, %s) t ORDER BY t.depth""", (conversation_id, leaf))).fetchall()
            persona = await (await conn.execute("""
                SELECT p.persona_code FROM app.conversations c JOIN app.personas p USING (persona_id)
                WHERE c.conversation_id = %s""", (conversation_id,))).fetchone()
        if not rows:
            raise LookupError(f"conversation {conversation_id} has no thread ending at {leaf}")
        window = [window_entry(r["id"], r["role"], r["content"], r["status"])
                  for r in rows[1:] if r["status"] in ("complete", "cancelled") and r["role"] in ("user", "assistant")]
        window = [w for w in window if w["text"]][-self.n:]
        ctx_k, meta_k, _ = self._keys(conversation_id)
        async with self.redis.pipeline(transaction=True) as p:
            p.delete(ctx_k)
            if window:
                p.rpush(ctx_k, *[json.dumps(w) for w in window])
            p.hdel(meta_k, "system_prompt")          # written by older versions
            p.hset(meta_k, mapping={"leaf": leaf,
                                    "persona": persona["persona_code"] if persona else "",
                                    "built_at": str(int(time.time())), "source": reason})
            p.expire(ctx_k, self.ttl).expire(meta_k, self.ttl)
            await p.execute()
        return ContextWindow(persona["persona_code"] if persona else "", window, reason, leaf)

    # -- write --------------------------------------------------------------------------
    async def append(self, conversation_id: str, message: dict, new_leaf: str) -> None:
        """Write-through after Postgres commit. Keeps the last N, moves the leaf, refreshes TTL."""
        message = scrub(message) if message.get("role") == "assistant" else message   # house style
        ctx_k, meta_k, _ = self._keys(conversation_id)
        if not await self.redis.exists(meta_k):
            return       # nothing cached (expired); the next load rehydrates from Postgres
        async with self.redis.pipeline(transaction=True) as p:
            p.rpush(ctx_k, json.dumps(message)).ltrim(ctx_k, -self.n, -1)
            p.hset(meta_k, "leaf", new_leaf)
            p.expire(ctx_k, self.ttl).expire(meta_k, self.ttl)
            await p.execute()

    async def invalidate(self, conversation_id: str) -> None:
        ctx_k, meta_k, _ = self._keys(conversation_id)
        await self.redis.delete(ctx_k, meta_k)

    # -- single-flight -------------------------------------------------------------------
    async def acquire(self, conversation_id: str, seconds: int = 300) -> str | None:
        token = uuid.uuid4().hex
        ok = await self.redis.set(self._keys(conversation_id)[2], token, nx=True, ex=seconds)
        return token if ok else None

    async def release(self, conversation_id: str, token: str) -> None:
        await self.redis.eval(RELEASE_LOCK, 1, self._keys(conversation_id)[2], token)

    async def running(self, conversation_id: str) -> bool:
        """Is a turn in flight in this conversation (on any API worker)?"""
        return bool(await self.redis.exists(self._keys(conversation_id)[2]))

    # -- stop ----------------------------------------------------------------------------
    @staticmethod
    def _stop_key(cid: str) -> str:
        return f"conv:{cid}:stop"

    async def request_stop(self, conversation_id: str, seconds: int = 60) -> None:
        await self.redis.set(self._stop_key(conversation_id), "1", ex=seconds)

    async def take_stop(self, conversation_id: str) -> bool:
        """True once if a stop was requested (the flag is consumed)."""
        return bool(await self.redis.getdel(self._stop_key(conversation_id)))

    async def clear_stop(self, conversation_id: str) -> None:
        await self.redis.delete(self._stop_key(conversation_id))

    # -- steer ---------------------------------------------------------------------------
    @staticmethod
    def _steer_key(cid: str) -> str:
        return f"conv:{cid}:steer"

    async def push_steer(self, conversation_id: str, text: str, seconds: int = 300) -> None:
        """A note for the in-flight turn, received by an API worker that isn't running it."""
        k = self._steer_key(conversation_id)
        async with self.redis.pipeline(transaction=True) as p:
            p.rpush(k, text).expire(k, seconds)
            await p.execute()

    async def take_steers(self, conversation_id: str) -> list[str]:
        """The notes waiting for the in-flight turn, oldest first (taken: each is returned once)."""
        k = self._steer_key(conversation_id)
        async with self.redis.pipeline(transaction=True) as p:
            p.lrange(k, 0, -1).delete(k)
            items, _ = await p.execute()
        return list(items or [])

    async def clear_steers(self, conversation_id: str) -> None:
        """Drop notes left for an earlier turn (a new turn starts with an empty inbox)."""
        await self.redis.delete(self._steer_key(conversation_id))

    async def inspect(self, conversation_id: str) -> dict:
        ctx_k, meta_k, _ = self._keys(conversation_id)
        async with self.redis.pipeline(transaction=False) as p:
            p.hgetall(meta_k).lrange(ctx_k, 0, -1).ttl(ctx_k)
            meta, items, ttl = await p.execute()
        meta.pop("system_prompt", None)
        return {"cached": bool(meta), "meta": meta, "messages": [json.loads(i) for i in items], "ttl_seconds": ttl}
