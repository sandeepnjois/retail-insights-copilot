"""Governance queries over the app schema: who used the copilot, how well it did, which agents ran.

Everything reads app.v_chat_turns (one row per assistant reply + its question) and app.tool_calls.
Days are bucketed in the tenant's timezone, so "today" means the same thing as in the UI.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.chat.repository import _row, decode_cursor, encode_cursor

TZ = "America/Los_Angeles"
ADMIN_ROLE = "platform_admin"

TURN_COLS = """t.message_id, t.conversation_id, t.conversation_title, t.conversation_status, t.username,
               t.display_name, t.persona_code, t.persona_name, t.asked_at, t.completed_at, t.status, t.model,
               t.stop_reason, t.latency_ms, t.input_tokens, t.output_tokens, t.agents, t.llm_calls, t.trace_id,
               t.feedback_rating, t.feedback_comment, t.tool_calls, t.tool_errors"""


@dataclass
class TurnFilter:
    date_from: date | None = None
    date_to: date | None = None
    username: str | None = None
    persona: str | None = None
    only: str | None = None          # errors | negative | tool_errors | traced

    def where(self, alias: str = "t") -> tuple[str, dict]:
        c, p = ["true"], {"tz": TZ}
        if self.date_from:
            c.append(f"({alias}.asked_at AT TIME ZONE %(tz)s)::date >= %(date_from)s")
            p["date_from"] = self.date_from
        if self.date_to:
            c.append(f"({alias}.asked_at AT TIME ZONE %(tz)s)::date <= %(date_to)s")
            p["date_to"] = self.date_to
        if self.username:   # an account also matches its workspaces (<account>~<profile>)
            c.append(f"({alias}.username = %(username)s OR left({alias}.username, length(%(username)s) + 1) = %(username)s || '~')")
            p["username"] = self.username
        if self.persona:
            c.append(f"{alias}.persona_code = %(persona)s")
            p["persona"] = self.persona
        c.append({"errors": f"{alias}.status = 'error'", "negative": f"{alias}.feedback_rating = -1",
                  "tool_errors": f"{alias}.tool_errors > 0", "traced": f"{alias}.trace_id IS NOT NULL"}
                 .get(self.only or "", "true"))
        return " AND ".join(c), p


def _num(v):
    """Postgres numerics -> JSON numbers."""
    return None if v is None else float(v) if not isinstance(v, int) else v


class AdminRepository:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    # -- identity ------------------------------------------------------------------------------
    async def list_admins(self) -> list[dict]:
        """Admin tiles for the landing page."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT u.username, u.display_name, array_agg(r.role ORDER BY r.role) AS roles
                FROM app.user_roles r JOIN app.users u USING (user_id)
                WHERE u.is_active GROUP BY u.user_id ORDER BY u.username""")).fetchall()
        return [dict(r) for r in rows]

    async def has_role(self, user_id: str, role: str = ADMIN_ROLE) -> bool:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("SELECT 1 FROM app.user_roles WHERE user_id = %s AND role = %s",
                                          (user_id, role))).fetchone()
        return r is not None

    # -- usage dashboard -------------------------------------------------------------------------
    async def overview(self, f: TurnFilter) -> dict:
        where, p = f.where()
        async with self.pool.connection() as conn:
            totals = await (await conn.execute(f"""
                SELECT count(*) AS turns, count(DISTINCT t.conversation_id) AS conversations,
                       count(DISTINCT t.username) AS users,
                       round(avg(t.latency_ms)) AS avg_latency_ms,
                       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY t.latency_ms)) AS p50_latency_ms,
                       round(percentile_cont(0.95) WITHIN GROUP (ORDER BY t.latency_ms)) AS p95_latency_ms,
                       count(*) FILTER (WHERE t.status = 'error') AS errors,
                       count(*) FILTER (WHERE t.tool_errors > 0) AS turns_with_tool_errors,
                       count(*) FILTER (WHERE t.feedback_rating = 1) AS thumbs_up,
                       count(*) FILTER (WHERE t.feedback_rating = -1) AS thumbs_down,
                       COALESCE(sum(t.input_tokens), 0) AS input_tokens,
                       COALESCE(sum(t.output_tokens), 0) AS output_tokens,
                       COALESCE(sum(t.tool_calls), 0) AS tool_calls,
                       COALESCE(sum(t.tool_errors), 0) AS tool_errors,
                       count(*) FILTER (WHERE t.trace_id IS NOT NULL) AS traced,
                       count(*) FILTER (WHERE t.stop_reason = 'cache') AS cache_hits,
                       min(t.asked_at) AS first_at, max(t.asked_at) AS last_at
                FROM app.v_chat_turns t WHERE {where}""", p)).fetchone()
            by_day = await (await conn.execute(f"""
                SELECT (t.asked_at AT TIME ZONE %(tz)s)::date AS day, t.persona_code, t.persona_name,
                       count(*) AS turns, count(*) FILTER (WHERE t.status = 'error') AS errors,
                       round(avg(t.latency_ms)) AS avg_latency_ms
                FROM app.v_chat_turns t WHERE {where}
                GROUP BY 1, 2, 3 ORDER BY 1, 2""", p)).fetchall()
            by_user = await (await conn.execute(f"""
                SELECT t.username, t.display_name, t.persona_code, t.persona_name,
                       count(*) AS turns, count(DISTINCT t.conversation_id) AS conversations,
                       count(*) FILTER (WHERE t.status = 'error') AS errors,
                       count(*) FILTER (WHERE t.tool_errors > 0) AS turns_with_tool_errors,
                       round(avg(t.latency_ms)) AS avg_latency_ms,
                       count(*) FILTER (WHERE t.feedback_rating = 1) AS thumbs_up,
                       count(*) FILTER (WHERE t.feedback_rating = -1) AS thumbs_down,
                       COALESCE(sum(t.input_tokens + t.output_tokens), 0) AS tokens,
                       max(t.asked_at) AS last_at
                FROM app.v_chat_turns t WHERE {where}
                GROUP BY 1, 2, 3, 4 ORDER BY turns DESC, t.username""", p)).fetchall()
            by_tool = await (await conn.execute(f"""
                SELECT tc.agent_name, tc.tool_name, count(*) AS calls,
                       count(*) FILTER (WHERE tc.status <> 'success') AS errors,
                       round(avg(tc.duration_ms)) AS avg_ms,
                       round(percentile_cont(0.95) WITHIN GROUP (ORDER BY tc.duration_ms)) AS p95_ms,
                       round(avg(tc.row_count)) AS avg_rows
                FROM app.tool_calls tc JOIN app.v_chat_turns t ON t.message_id = tc.message_id
                WHERE {where}
                GROUP BY 1, 2 ORDER BY (tc.agent_name = 'copilot') DESC, tc.agent_name, calls DESC""", p)).fetchall()

        def clean(r: dict) -> dict:
            return {k: (_num(v) if k not in ("day", "first_at", "last_at") and not isinstance(v, str) else v)
                    for k, v in _row(dict(r)).items()}

        return {"totals": clean(totals), "by_day": [clean(r) for r in by_day],
                "by_user": [clean(r) for r in by_user], "by_tool": [clean(r) for r in by_tool]}

    # -- turns (trace list) --------------------------------------------------------------------
    async def turns(self, f: TurnFilter, limit: int = 50, cursor: str | None = None) -> dict:
        where, p = f.where()
        if cursor:
            ts, mid = decode_cursor(cursor)
            where += " AND (t.asked_at, t.message_id) < (%(c_ts)s, %(c_id)s)"
            p.update(c_ts=datetime.fromisoformat(ts), c_id=mid)
        p["limit"] = limit + 1
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {TURN_COLS}, left(t.question, 400) AS question
                FROM app.v_chat_turns t WHERE {where}
                ORDER BY t.asked_at DESC, t.message_id DESC LIMIT %(limit)s""", p)).fetchall()
        more = len(rows) > limit
        rows = rows[:limit]
        nxt = encode_cursor(rows[-1]["asked_at"], str(rows[-1]["message_id"])) if more and rows else None
        return {"items": [_row(dict(r)) for r in rows], "next_cursor": nxt}

    async def turn(self, message_id: str) -> dict | None:
        """One turn in full: question, answer, sources and the tool-call audit."""
        async with self.pool.connection() as conn:
            t = await (await conn.execute(f"""
                SELECT {TURN_COLS}, t.question, t.error, m.content, m.metadata
                FROM app.v_chat_turns t JOIN app.messages m ON m.message_id = t.message_id
                WHERE t.message_id = %s""", (message_id,))).fetchone()
            if not t:
                return None
            calls = await (await conn.execute("""
                SELECT tc.tool_call_id, tc.tool_use_id, tc.agent_name, tc.tool_name, tc.a2a_task_id, tc.input, tc.output,
                       tc.status, tc.sql_text, tc.row_count, tc.data_scope, tc.duration_ms, tc.error_message, tc.created_at,
                       vq.query_id AS verified_query_id, vq.status AS verified_status
                FROM app.tool_calls tc
                LEFT JOIN LATERAL (     -- already in the verified-query queue (from this call or the same SQL)?
                    SELECT q.query_id, q.status FROM app.verified_query_sources s
                    JOIN app.verified_queries q USING (query_id)
                    WHERE s.tool_call_id = tc.tool_call_id OR (tc.tool_name = 'run_sql' AND q.original_sql = tc.sql_text)
                    LIMIT 1) vq ON true
                WHERE tc.message_id = %s
                ORDER BY (tc.agent_name = 'copilot'), tc.created_at, tc.tool_call_id""", (message_id,))).fetchall()
        out = _row(dict(t))
        content = out.pop("content") or []
        out["answer"] = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
        out["sources"] = [{k: b.get(k) for k in ("id", "kind", "agent", "title", "cited", "sql", "row_count",
                                                 "sop_id", "section", "tables", "scope")}
                          for b in content if b.get("type") == "citation"]
        out["charts"] = [{"id": b.get("id"), "title": b.get("title"), "format": b.get("format")}
                         for b in content if b.get("type") == "chart"]
        out["audit"] = [_row(dict(c)) for c in calls]
        return out
