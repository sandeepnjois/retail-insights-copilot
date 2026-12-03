"""Semantic answer cache: reuse a recent answer when the same question is asked again in the same scope.

    first question of a chat (no files) ──► lookup ── hit ──► copy the source answer (text, charts, sources)
                                               │              no LLM calls, no credits; audited as `answer_cache`
                                               └─ miss ──► normal turn ──► save (if it was a substantive answer)

What makes a hit (all of them):
  * scope     tenant, persona and exactly the same scope units: users entitled to the same data share answers. An
              answer that names its original asker is only reused for that user.
  * versions  same model, same data version (writes to the tenant data and KPI / persona definitions), same
              context version (use-case profile), and every prompt version the answer used is still served.
  * question  embedding similarity >= ANSWER_CACHE_MIN_SIMILARITY AND exactly the same distinguishing terms.
              Embeddings alone confuse questions that differ in one decisive word: "why did conversion dip in late
              August" vs "... late September" scores 0.97, higher than real paraphrases (~0.91). So numbers, months,
              periods, ranking words (top / worst), question words (why / what) and the domain vocabulary (scope
              units, KPIs, tenant values, knowledge documents) must be identical. Doubtful cases miss, which only costs
              a normal answer.
  * freshness not expired (ANSWER_CACHE_TTL_HOURS), not invalidated (👎 on the answer, refreshed, flushed).

Follow-up questions are never cached: their meaning depends on the conversation before them.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from insights_copilot.chat.assist import vocabulary
from insights_copilot.config import settings
from insights_copilot.llm import active_model, aembed
from insights_copilot.prompts.registry import registry
from insights_copilot.usecase import usecase

log = logging.getLogger("answer_cache")

# Words that change what a question asks even when the rest is identical. Domain terms come from the vocabulary.
GUARD_WORDS = set(["what", "which", "why", "how", "when", "who", "where", "whose", "january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "q1", "q2", "q3", "q4", "h1", "h2", "ytd", "mtd", "wtd", "fy", "today", "yesterday", "tomorrow", "day", "days", "week", "weeks", "weekend", "weekday", "weekdays", "month", "months", "quarter", "quarters", "year", "years", "daily", "weekly", "monthly", "quarterly", "yearly", "annual", "annually", "last", "this", "next", "previous", "prior", "current", "recent", "latest", "early", "late", "mid", "first", "second", "third", "final", "top", "bottom", "best", "worst", "highest", "lowest", "most", "least", "max", "min", "maximum", "minimum", "biggest", "smallest", "largest", "increase", "decrease", "increased", "decreased", "up", "down", "rise", "fall", "growth", "decline", "improve", "improved", "drop", "dropped", "dip", "above", "below", "over", "under", "more", "less", "fewer", "than", "vs", "versus", "compare", "compared", "comparison", "plan", "target", "budget", "forecast", "ly", "not", "no", "without", "excluding", "except", "exclude", "only", "by", "per", "each", "total", "average", "overall", "breakdown", "trend", "share", "deck", "slide", "slides", "presentation", "powerpoint", "pptx", "pdf", "docx", "word", "document", "report", "excel", "xlsx", "csv", "spreadsheet", "export", "download", "infographic", "image", "picture", "illustration", "summary", "summarize", "summarise"])
# Single words of domain terms count too ("conversion" from "Conversion Rate"), except words that only restate
# the user's own scope (the pack's scope words) or are too generic to tell questions apart
_GENERIC_WORDS = {"with", "from", "that", "this", "your", "their", "into", "over"}


def _scope_words() -> set[str]:
    s = usecase().scope
    return _GENERIC_WORDS | {w.lower() for w in (s.unit, s.units, s.group, f"{s.group}s")}
_NUM = re.compile(r"\d+(?:\.\d+)?")
_DATA_TABLES = ("kpi_definitions", "kpi_thresholds", "personas", "persona_kpis")


def normalise(text: str) -> str:
    t = text.lower().replace("’", "'").replace("%", " percent ")
    t = re.sub(r"[^a-z0-9.]+", " ", t)
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)
    return " ".join(t.split())


def entities(question: str, terms: list[str]) -> list[str]:
    """The distinguishing terms of a question: guard words, numbers and domain terms it mentions."""
    q = normalise(question)
    padded = f" {q} "
    found = {w for w in q.split() if w in GUARD_WORDS}
    found |= set(_NUM.findall(q))
    words = set(q.split())
    skip = _scope_words()
    for t in terms:
        n = normalise(t)
        if n and f" {n} " in padded:
            found.add(n)
        found |= {w for w in n.split() if len(w) >= 4 and w in words and w not in skip}
    return sorted(found)


def scope_key(user: dict, persona: str) -> str:
    """Who may share an answer: same tenant, persona and data scope, and the same answer-shaping settings (answer
    style, number format, default focus, custom instructions; users on the defaults share one cache)."""
    ids = sorted(s["id"] if isinstance(s, dict) else str(s) for s in user.get("scope") or [])
    key = f"{user['tenant_id']}|{persona}|{','.join(ids)}"
    return f"{key}|{user['prefs_fingerprint']}" if user.get("prefs_fingerprint") else key


def _vector(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


@dataclass
class Probe:
    """What a cacheable question looks like: computed once per turn, used for the lookup and for storing."""
    question: str
    norm: str
    entities: list[str]
    embedding: list[float]
    scope_key: str
    data_version: str
    context_version: str


@dataclass
class CacheHit:
    entry_id: str
    source_message_id: str
    similarity: float
    cached_at: str
    question: str
    content: list[dict] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    title: str | None = None
    prompts: list[dict] = field(default_factory=list)
    model: str = ""


class AnswerCache:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool
        self._data_version: tuple[float, str] | None = None
        self._terms: dict[tuple[str, str], tuple[float, list[str]]] = {}
        self._context_version = hashlib.md5(usecase().path.read_bytes()).hexdigest()

    @property
    def enabled(self) -> bool:
        return settings().answer_cache_enabled

    # -- versions --------------------------------------------------------------------------------
    async def data_version(self) -> str:
        """Fingerprint of writes to the tenant data and the definitions answers depend on (Postgres statistics:
        table identity and insert / update / delete counters). Any load or edit changes it. Cached for 30s."""
        now = time.monotonic()
        if self._data_version and self._data_version[0] > now:
            return self._data_version[1]
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                SELECT md5(string_agg(relid::text || ':' || n_tup_ins || ':' || n_tup_upd || ':' || n_tup_del, ','
                                      ORDER BY relid)) AS v
                FROM pg_stat_user_tables
                WHERE schemaname = 'tenant' OR (schemaname = 'app' AND relname = ANY(%s))""",
                (list(_DATA_TABLES),))).fetchone()
        v = r["v"] or "0" * 32
        self._data_version = (now + 30, v)
        return v

    async def _terms_for(self, user: dict, persona: str) -> list[str]:
        """Domain vocabulary for the guard (the composer's autocomplete terms), cached per user for 10 minutes."""
        key, now = (user["user_id"], persona), time.monotonic()
        hit = self._terms.get(key)
        if hit and hit[0] > now:
            return hit[1]
        vocab = await vocabulary(self.pool, user, persona, [], [])
        terms = [t["text"] for t in vocab["terms"]]
        self._terms[key] = (now + 600, terms)
        return terms

    async def probe(self, user: dict, persona: str, question: str) -> Probe:
        [vector] = await aembed([" ".join(question.split())[:2000]])
        return Probe(question=question, norm=normalise(question),
                     entities=entities(question, await self._terms_for(user, persona)), embedding=vector,
                     scope_key=scope_key(user, persona), data_version=await self.data_version(),
                     context_version=self._context_version)

    @staticmethod
    async def _prompts_current(prompts: list[dict]) -> bool:
        reg = registry()
        prefix = f"{reg.namespace}." if reg.namespace else ""
        for p in prompts:
            name = p.get("name", "")
            current = await reg.aget(name[len(prefix):] if prefix and name.startswith(prefix) else name)
            if str(current.version) != str(p.get("version")):
                return False
        return True

    # -- read ------------------------------------------------------------------------------------
    async def lookup(self, probe: Probe, user: dict) -> CacheHit | None:
        s = settings()
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT e.entry_id::text, e.source_message_id::text, e.user_id::text, e.entities, e.prompts, e.model,
                       e.question, e.created_at, 1 - (e.embedding <=> %(v)s::vector) AS similarity,
                       u.display_name AS asked_by
                FROM app.answer_cache e JOIN app.users u ON u.user_id = e.user_id
                WHERE e.scope_key = %(scope)s AND e.data_version = %(dv)s AND e.context_version = %(cv)s
                  AND e.model = %(model)s AND e.invalidated_at IS NULL AND e.expires_at > now()
                ORDER BY e.embedding <=> %(v)s::vector, e.created_at DESC
                LIMIT 5""", {"v": _vector(probe.embedding), "scope": probe.scope_key, "dv": probe.data_version,
                             "cv": probe.context_version, "model": active_model()})).fetchall()
        for r in rows:
            if r["similarity"] < s.answer_cache_min_similarity:
                break
            if list(r["entities"]) != probe.entities:
                continue
            if not await self._prompts_current(r["prompts"] or []):
                continue
            hit = await self._source(r["source_message_id"])
            if not hit:
                continue
            if r["user_id"] != user["user_id"] and _names(hit["text"], r["asked_by"]):
                continue                       # the answer addresses its original asker by name
            return CacheHit(entry_id=r["entry_id"], source_message_id=r["source_message_id"],
                            similarity=round(float(r["similarity"]), 4), cached_at=r["created_at"].isoformat(),
                            question=r["question"], content=hit["content"], suggestions=hit["suggestions"],
                            title=hit["title"], prompts=r["prompts"] or [], model=r["model"])
        return None

    async def _source(self, message_id: str) -> dict | None:
        async with self.pool.connection() as conn:
            m = await (await conn.execute("""
                SELECT m.content, m.metadata, m.status, c.title FROM app.messages m
                JOIN app.conversations c USING (conversation_id) WHERE m.message_id = %s""", (message_id,))).fetchone()
        if not m or m["status"] != "complete":
            return None
        content = [b for b in m["content"] if b.get("type") in ("text", "chart", "citation")]
        text = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
        if not text.strip():
            return None
        return {"content": content, "text": text, "suggestions": list((m["metadata"] or {}).get("suggestions") or []),
                "title": m["title"]}

    async def record_hit(self, entry_id: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE app.answer_cache SET hits = hits + 1, last_hit_at = now() WHERE entry_id = %s",
                               (entry_id,))

    # -- write -----------------------------------------------------------------------------------
    async def store(self, probe: Probe, user: dict, persona: str, message_id: str, model: str,
                    prompts: list[dict], supersede: bool = False) -> str:
        """Cache a substantive first answer. `supersede` (a refresh) retires the entries it replaces."""
        s = settings()
        async with self.pool.connection() as conn, conn.transaction():
            if supersede:
                await conn.execute("""
                    UPDATE app.answer_cache SET invalidated_at = now(), invalidated_reason = 'refreshed'
                    WHERE scope_key = %(scope)s AND invalidated_at IS NULL AND entities = %(ent)s
                      AND (question_norm = %(norm)s OR 1 - (embedding <=> %(v)s::vector) >= %(min)s)""",
                    {"scope": probe.scope_key, "ent": probe.entities, "norm": probe.norm, "v": _vector(probe.embedding),
                     "min": s.answer_cache_min_similarity})
            r = await (await conn.execute("""
                INSERT INTO app.answer_cache (tenant_id, scope_key, persona_code, data_scope, user_id, question,
                    question_norm, entities, embedding, source_message_id, model, prompts, data_version, context_version,
                    expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s, %s, %s,
                        now() + make_interval(hours => %s))
                RETURNING entry_id::text""",
                (user["tenant_id"], probe.scope_key, persona, sorted(x["id"] for x in user.get("scope") or []),
                 user["user_id"], probe.question, probe.norm, probe.entities, _vector(probe.embedding), message_id,
                 model, Jsonb([{"name": p["name"], "version": str(p["version"])} for p in prompts]),
                 probe.data_version, probe.context_version, s.answer_cache_ttl_hours))).fetchone()
            await conn.execute("""DELETE FROM app.answer_cache
                                  WHERE COALESCE(invalidated_at, expires_at) < now() - interval '14 days'""")
        return r["entry_id"]

    async def invalidate_message(self, message_id: str, reason: str = "thumbs_down") -> int:
        """👎 on an answer: stop serving it, whether it was the source of an entry or itself a cached copy."""
        async with self.pool.connection() as conn:
            r = await conn.execute("""
                UPDATE app.answer_cache e SET invalidated_at = now(), invalidated_reason = %s
                WHERE e.invalidated_at IS NULL AND (e.source_message_id = %s OR e.entry_id::text = (
                    SELECT m.metadata->'cache'->>'entry_id' FROM app.messages m WHERE m.message_id = %s))""",
                (reason, message_id, message_id))
        return r.rowcount

    async def flush(self) -> int:
        async with self.pool.connection() as conn:
            r = await conn.execute("""UPDATE app.answer_cache SET invalidated_at = now(), invalidated_reason = 'flushed'
                                      WHERE invalidated_at IS NULL""")
        return r.rowcount

    async def stats(self) -> dict[str, Any]:
        dv = await self.data_version()
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                SELECT count(*) FILTER (WHERE invalidated_at IS NULL AND expires_at > now() AND data_version = %s) AS live,
                       count(*) AS total, COALESCE(sum(hits), 0) AS hits
                FROM app.answer_cache""", (dv,))).fetchone()
        return {**dict(r), "enabled": self.enabled, "ttl_hours": settings().answer_cache_ttl_hours,
                "min_similarity": settings().answer_cache_min_similarity}


def _names(text: str, display_name: str | None) -> bool:
    """Does the answer mention the person (full name or first name)?"""
    if not display_name:
        return False
    parts = [display_name, display_name.split()[0]] if display_name.split() else [display_name]
    return any(len(p) >= 3 and re.search(rf"\b{re.escape(p)}\b", text, re.IGNORECASE) for p in parts)


def cache_meta(hit: CacheHit) -> dict:
    """What a cached answer records about where it came from (message metadata.cache)."""
    return {"entry_id": hit.entry_id, "source_message_id": hit.source_message_id, "cached_at": hit.cached_at,
            "similarity": hit.similarity, "question": hit.question}


__all__ = ["AnswerCache", "CacheHit", "Probe", "cache_meta", "entities", "normalise", "scope_key"]
