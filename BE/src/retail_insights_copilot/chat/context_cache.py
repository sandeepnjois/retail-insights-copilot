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
  conv:{id}:ctx   LIST  JSON messages {id, role, text}, oldest first, at most N
  conv:{id}:meta  HASH  leaf, persona, built_at, source
  conv:{id}:lock  STR   holder id of an in-flight turn (short TTL)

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

RELEASE_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end
"""


@dataclass
class ContextWindow:
    persona: str
    messages: list[dict]       # previous messages, oldest first: {id, role, text}
    source: str                # cache | rehydrated:miss | rehydrated:stale
    leaf: str


def message_text(content: list[dict]) -> str:
    return "\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()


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
        window = [{"id": r["id"], "role": r["role"], "text": message_text(r["content"])}
                  for r in rows[1:] if r["status"] == "complete" and r["role"] in ("user", "assistant")]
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

    async def inspect(self, conversation_id: str) -> dict:
        ctx_k, meta_k, _ = self._keys(conversation_id)
        async with self.redis.pipeline(transaction=False) as p:
            p.hgetall(meta_k).lrange(ctx_k, 0, -1).ttl(ctx_k)
            meta, items, ttl = await p.execute()
        meta.pop("system_prompt", None)
        return {"cached": bool(meta), "meta": meta, "messages": [json.loads(i) for i in items], "ttl_seconds": ttl}
