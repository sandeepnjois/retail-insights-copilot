"""Verified queries in Postgres: candidates, the review queue, approval and retrieval.

    👍 on an answer ──► from_feedback: each run_sql result the answer cites ─┐
    admin flags a run_sql call in a turn's audit log ──► flag ───────────────┤
                                                                            ▼
                     app.verified_queries (status candidate; one row per distinct SQL, fingerprinted)
                       + app.verified_query_sources (the answers it came from)
                                                                            │ admin: name, questions, parameters
                                                                            ▼ test run, approve
                     status approved, version + 1, questions embedded ──► app.verified_query_examples
                                                                            │
     Data Analyst ──MCP── search_verified_queries (cosine over the examples) ┘ ──► run_verified_query

A 👍 changed to 👎 withdraws that evidence. A candidate left with no evidence and never edited is removed.
"""

from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from insights_copilot.chat.repository import _row
from insights_copilot.security.scope import all_scope_ids
from insights_copilot.security.sql_guard import SqlRejected, check_sql
from insights_copilot.usecase import usecase
from insights_copilot.verified.template import fingerprint

STATUSES = ("candidate", "approved", "rejected", "retired")
DATA_TOOLS = ("run_sql", "run_kpi", "run_kpi_by_period", "run_verified_query")

LIST_COLS = """q.query_id, q.status, q.name, q.description, q.questions, q.original_question, q.tables, q.version,
               q.personas, q.created_at, q.updated_at, q.reviewed_at, ru.display_name AS reviewed_by_name,
               ev.upvotes, ev.flags, ev.last_evidence_at,
               u.uses, u.answers, u.thumbs_up, u.thumbs_down, u.errors, u.last_used_at"""
LIST_FROM = """app.verified_queries q
               JOIN app.v_verified_query_usage u USING (query_id)
               LEFT JOIN app.users ru ON ru.user_id = q.reviewed_by
               LEFT JOIN LATERAL (
                   SELECT count(*) FILTER (WHERE s.origin = 'feedback') AS upvotes,
                          count(*) FILTER (WHERE s.origin = 'admin')    AS flags,
                          max(s.created_at)                              AS last_evidence_at
                   FROM app.verified_query_sources s WHERE s.query_id = q.query_id) ev ON true"""


def vector_literal(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


class VerifiedQueryRepository:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    # -- catalog facts the checks need -------------------------------------------------------------
    async def allowed_tables(self) -> set[str]:
        """The tenant tables agent SQL may read (the same set the tenant-data MCP server allows)."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'tenant' AND c.relkind = 'r' AND c.relname NOT LIKE 'kb\\_%%'""")).fetchall()
        return {r["relname"] for r in rows}

    async def scope_ids(self) -> set[str]:
        """Every scope unit id of the tenant (to spot hard-coded ids in a template)."""
        async with self.pool.connection() as conn:
            return set(await all_scope_ids(conn))

    async def personas(self) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(
                "SELECT persona_code, display_name FROM app.personas ORDER BY display_name")).fetchall()
        return [dict(r) for r in rows]

    # -- candidates ----------------------------------------------------------------------------
    async def _candidate(self, conn, tenant_id, sql_text: str, question: str | None, tables: list[str]) -> tuple[str, bool]:
        fp = fingerprint(sql_text)
        row = await (await conn.execute("""
            INSERT INTO app.verified_queries (tenant_id, sql_template, original_sql, original_question,
                                              sql_fingerprint, tables)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (tenant_id, sql_fingerprint) DO NOTHING RETURNING query_id""",
            (tenant_id, sql_text, sql_text, (question or "")[:2000] or None, fp, tables))).fetchone()
        if row:
            return str(row["query_id"]), True
        row = await (await conn.execute(
            "SELECT query_id FROM app.verified_queries WHERE tenant_id = %s AND sql_fingerprint = %s",
            (tenant_id, fp))).fetchone()
        return str(row["query_id"]), False

    async def _tables(self, sql_text: str, allowed: set[str]) -> list[str]:
        try:
            return check_sql(sql_text, allowed).tables
        except SqlRejected:
            return []

    async def from_feedback(self, message_id: str) -> int:
        """A 👍 answer: every agent-written query it cites (from a run_sql call in that turn) becomes a candidate,
        or gains this answer as evidence. Returns how many candidates were created."""
        allowed = await self.allowed_tables()
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT c.tenant_id, b->>'sql' AS sql_text, t.tool_call_id,
                       (SELECT string_agg(x->>'text', E'\n') FROM app.messages um, jsonb_array_elements(um.content) x
                        WHERE um.message_id = m.parent_message_id AND x->>'type' = 'text') AS question
                FROM app.messages m
                JOIN app.conversations c USING (conversation_id)
                CROSS JOIN LATERAL jsonb_array_elements(m.content) b
                JOIN LATERAL (SELECT tc.tool_call_id FROM app.tool_calls tc
                              WHERE tc.message_id = m.message_id AND tc.tool_name = 'run_sql' AND tc.status = 'success'
                                AND tc.sql_text = b->>'sql'
                              ORDER BY tc.created_at LIMIT 1) t ON true
                WHERE m.message_id = %s AND m.role = 'assistant' AND b->>'type' = 'citation' AND b->>'kind' = 'sql'
                  AND b->'verified' IS NULL
                  AND COALESCE((b->>'cited')::boolean, true) AND NOT COALESCE((b->>'reused')::boolean, false)""",
                (message_id,))).fetchall()
            created = 0
            for r in rows:
                qid, new = await self._candidate(conn, r["tenant_id"], r["sql_text"], r["question"],
                                                 await self._tables(r["sql_text"], allowed))
                created += new
                await conn.execute("""
                    INSERT INTO app.verified_query_sources (query_id, message_id, origin, tool_call_id)
                    VALUES (%s, %s, 'feedback', %s) ON CONFLICT DO NOTHING""", (qid, message_id, r["tool_call_id"]))
        return created

    async def drop_feedback(self, message_id: str) -> None:
        """The 👍 was withdrawn: remove it as evidence; drop untouched candidates nothing else supports."""
        async with self.pool.connection() as conn:
            gone = await (await conn.execute("""
                DELETE FROM app.verified_query_sources WHERE message_id = %s AND origin = 'feedback'
                RETURNING query_id""", (message_id,))).fetchall()
            if gone:
                await conn.execute("""
                    DELETE FROM app.verified_queries q
                    WHERE q.query_id = ANY(%s) AND q.status = 'candidate' AND q.name IS NULL
                      AND NOT EXISTS (SELECT 1 FROM app.verified_query_sources s WHERE s.query_id = q.query_id)""",
                    ([r["query_id"] for r in gone],))

    async def import_feedback(self) -> int:
        """Every 👍 answer so far (idempotent). Returns how many candidates were created."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("SELECT DISTINCT message_id FROM app.message_feedback WHERE rating = 1")).fetchall()
        return sum([await self.from_feedback(str(r["message_id"])) for r in rows])

    async def flag(self, tool_call_id: str, admin_id: str) -> tuple[str, bool]:
        """An admin proposes one agent-written query from a turn's audit log."""
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                SELECT tc.message_id, tc.sql_text, tc.tool_name, tc.status, c.tenant_id,
                       (SELECT string_agg(x->>'text', E'\n') FROM app.messages um, jsonb_array_elements(um.content) x
                        WHERE um.message_id = m.parent_message_id AND x->>'type' = 'text') AS question
                FROM app.tool_calls tc JOIN app.messages m USING (message_id) JOIN app.conversations c USING (conversation_id)
                WHERE tc.tool_call_id = %s""", (tool_call_id,))).fetchone()
        if not r:
            raise LookupError("Tool call not found.")
        if r["tool_name"] != "run_sql" or r["status"] != "success" or not r["sql_text"]:
            raise ValueError("Only a successful run_sql call (agent-written SQL) can become a verified query.")
        tables = await self._tables(r["sql_text"], await self.allowed_tables())
        async with self.pool.connection() as conn:
            qid, created = await self._candidate(conn, r["tenant_id"], r["sql_text"], r["question"], tables)
            await conn.execute("""
                INSERT INTO app.verified_query_sources (query_id, message_id, origin, tool_call_id, added_by)
                VALUES (%s, %s, 'admin', %s, %s) ON CONFLICT DO NOTHING""", (qid, r["message_id"], tool_call_id, admin_id))
        return qid, created

    # -- review queue --------------------------------------------------------------------------
    async def list(self, status: str | None = None, limit: int = 200) -> list[dict]:
        where, p = ("q.status = %s", [status]) if status else ("true", [])
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {LIST_COLS} FROM {LIST_FROM} WHERE {where}
                ORDER BY (q.status = 'candidate') DESC, COALESCE(ev.upvotes, 0) + COALESCE(ev.flags, 0) DESC,
                         q.updated_at DESC
                LIMIT %s""", (*p, limit))).fetchall()
        return [_row(dict(r)) for r in rows]

    async def stats(self, days: int = 30) -> dict:
        async with self.pool.connection() as conn:
            by_status = await (await conn.execute(
                "SELECT status, count(*) AS n FROM app.verified_queries GROUP BY 1")).fetchall()
            hit = await (await conn.execute("""
                WITH turns AS (
                    SELECT tc.message_id, bool_or(tc.tool_name = 'run_verified_query' AND tc.status = 'success') AS verified
                    FROM app.tool_calls tc
                    WHERE tc.agent_name = 'data_analyst' AND tc.tool_name = ANY(%s)
                      AND tc.created_at >= now() - make_interval(days => %s)
                    GROUP BY 1)
                SELECT count(*) AS data_turns, count(*) FILTER (WHERE t.verified) AS verified_turns,
                       count(*) FILTER (WHERE t.verified AND f.rating = -1) AS verified_thumbs_down,
                       count(*) FILTER (WHERE t.verified AND f.rating = 1) AS verified_thumbs_up
                FROM turns t LEFT JOIN app.message_feedback f USING (message_id)""",
                (list(DATA_TOOLS), days))).fetchone()
        counts = {s: 0 for s in STATUSES} | {r["status"]: r["n"] for r in by_status}
        dt = hit["data_turns"] or 0
        return {"counts": counts, "days": days, "data_turns": dt, "verified_turns": hit["verified_turns"],
                "hit_rate": round(hit["verified_turns"] / dt, 4) if dt else None,
                "verified_thumbs_up": hit["verified_thumbs_up"], "verified_thumbs_down": hit["verified_thumbs_down"]}

    async def get(self, query_id: str) -> dict | None:
        async with self.pool.connection() as conn:
            q = await (await conn.execute(f"""
                SELECT {LIST_COLS}, q.sql_template, q.parameters, q.original_sql, q.review_note, q.tenant_id
                FROM {LIST_FROM} WHERE q.query_id = %s""", (query_id,))).fetchone()
            if not q:
                return None
            sources = await (await conn.execute("""
                SELECT s.origin, s.created_at, s.message_id, m.conversation_id, ab.display_name AS added_by,
                       ow.username, ow.display_name, p.display_name AS persona_name, p.persona_code,
                       tc.data_scope, tc.tool_call_id,
                       (SELECT string_agg(x->>'text', E'\n') FROM app.messages um, jsonb_array_elements(um.content) x
                        WHERE um.message_id = m.parent_message_id AND x->>'type' = 'text') AS question
                FROM app.verified_query_sources s
                JOIN app.messages m USING (message_id)
                JOIN app.conversations c ON c.conversation_id = m.conversation_id
                JOIN app.users ow ON ow.user_id = c.user_id
                JOIN app.personas p ON p.persona_id = c.persona_id
                LEFT JOIN app.tool_calls tc ON tc.tool_call_id = s.tool_call_id
                LEFT JOIN app.users ab ON ab.user_id = s.added_by
                WHERE s.query_id = %s ORDER BY s.created_at DESC""", (query_id,))).fetchall()
            uses = await (await conn.execute("""
                SELECT tc.message_id, tc.created_at, tc.status, tc.input->'parameters' AS parameters, tc.row_count,
                       tc.error_message, tc.data_scope, ow.username, ow.display_name, f.rating
                FROM app.tool_calls tc
                JOIN app.messages m USING (message_id)
                JOIN app.conversations c ON c.conversation_id = m.conversation_id
                JOIN app.users ow ON ow.user_id = c.user_id
                LEFT JOIN app.message_feedback f ON f.message_id = tc.message_id
                WHERE tc.tool_name = 'run_verified_query' AND tc.input->>'query_id' = %s
                ORDER BY tc.created_at DESC LIMIT 20""", (query_id,))).fetchall()
        out = _row(dict(q))
        out.pop("tenant_id", None)
        out["sources"] = [_row(dict(s)) for s in sources]
        out["recent_uses"] = [_row(dict(u)) for u in uses]
        return out

    async def save(self, query_id: str, f: dict, conn=None) -> None:
        sql = """UPDATE app.verified_queries SET name = %s, description = %s, questions = %s, sql_template = %s,
                        parameters = %s, personas = %s, tables = %s WHERE query_id = %s"""
        args = (f.get("name") or None, f.get("description") or None, f.get("questions") or [], f["sql_template"],
                Jsonb(f.get("parameters") or []), f.get("personas") or [], f.get("tables") or [], query_id)
        if conn is not None:
            await conn.execute(sql, args)
            return
        async with self.pool.connection() as c:
            await c.execute(sql, args)

    async def approve(self, query_id: str, f: dict, examples: list[tuple[str, list[float]]], admin_id: str,
                      note: str | None) -> int:
        """Save the reviewed fields, rebuild the embedded examples and serve the query. Returns the new version."""
        async with self.pool.connection() as conn, conn.transaction():
            await self.save(query_id, f, conn)
            await conn.execute("DELETE FROM app.verified_query_examples WHERE query_id = %s", (query_id,))
            async with conn.cursor() as cur:
                await cur.executemany(
                    "INSERT INTO app.verified_query_examples (query_id, question, embedding) VALUES (%s, %s, %s::vector)"
                    " ON CONFLICT DO NOTHING",
                    [(query_id, q, vector_literal(e)) for q, e in examples])
            r = await (await conn.execute("""
                UPDATE app.verified_queries SET status = 'approved', version = version + 1, review_note = %s,
                       reviewed_by = %s, reviewed_at = now()
                WHERE query_id = %s RETURNING version""", (note, admin_id, query_id))).fetchone()
        return r["version"]

    async def set_status(self, query_id: str, status: str, admin_id: str, note: str | None) -> None:
        async with self.pool.connection() as conn, conn.transaction():
            if status != "approved":
                await conn.execute("DELETE FROM app.verified_query_examples WHERE query_id = %s", (query_id,))
            await conn.execute("""
                UPDATE app.verified_queries SET status = %s, review_note = COALESCE(%s, review_note), reviewed_by = %s,
                       reviewed_at = now() WHERE query_id = %s""", (status, note, admin_id, query_id))

    async def source_scope(self, query_id: str) -> dict | None:
        """The data scope of the most recent answer a query came from: a test run sees what that user saw."""
        c = usecase().app_columns
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                SELECT ow.user_id::text, ow.username, ow.display_name, p.persona_code, tc.data_scope,
                       (SELECT max(a.access_level) FROM app.user_data_access a WHERE a.user_id = ow.user_id) AS access_level,
                       (SELECT max(a.{c.group})::text FROM app.user_data_access a WHERE a.user_id = ow.user_id) AS scope_group
                FROM app.verified_query_sources s
                JOIN app.messages m USING (message_id)
                JOIN app.conversations c ON c.conversation_id = m.conversation_id
                JOIN app.users ow ON ow.user_id = c.user_id
                JOIN app.personas p ON p.persona_id = c.persona_id
                LEFT JOIN app.tool_calls tc ON tc.tool_call_id = s.tool_call_id
                WHERE s.query_id = %s ORDER BY (cardinality(tc.data_scope) > 0) DESC NULLS LAST, s.created_at DESC
                LIMIT 1""", (query_id,))).fetchone()
        return dict(r) if r else None

    # -- retrieval (agents) --------------------------------------------------------------------
    async def search(self, user_id: str, persona: str, embedding: list[float], k: int = 3,
                     min_similarity: float = 0.0) -> list[dict]:
        """Approved queries for this user's tenant and persona, by best-matching example question."""
        vec = vector_literal(embedding)
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                WITH hits AS (
                    SELECT e.query_id, e.question, 1 - (e.embedding <=> %(v)s::vector) AS similarity
                    FROM app.verified_query_examples e)
                SELECT q.query_id::text, q.name, q.description, q.parameters, q.version, q.tables,
                       round(max(h.similarity)::numeric, 3)::float8 AS similarity,
                       (array_agg(h.question ORDER BY h.similarity DESC))[1] AS matched_question
                FROM hits h
                JOIN app.verified_queries q USING (query_id)
                JOIN app.users u ON u.tenant_id = q.tenant_id AND u.user_id = %(user)s
                WHERE q.status = 'approved' AND (cardinality(q.personas) = 0 OR %(persona)s = ANY(q.personas))
                GROUP BY q.query_id
                HAVING max(h.similarity) >= %(min)s
                ORDER BY max(h.similarity) DESC LIMIT %(k)s""",
                {"v": vec, "user": user_id, "persona": persona, "min": min_similarity, "k": k})).fetchall()
        return [_row(dict(r)) for r in rows]

    async def approved(self, query_id: str, user_id: str, persona: str) -> dict[str, Any] | None:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                SELECT q.query_id::text, q.name, q.description, q.sql_template, q.parameters, q.version, q.tables
                FROM app.verified_queries q JOIN app.users u ON u.tenant_id = q.tenant_id AND u.user_id = %s
                WHERE q.query_id = %s AND q.status = 'approved'
                  AND (cardinality(q.personas) = 0 OR %s = ANY(q.personas))""", (user_id, query_id, persona))).fetchone()
        return dict(r) if r else None
