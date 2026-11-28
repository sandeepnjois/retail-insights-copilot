"""Postgres persistence for the chat app (app schema). All reads are scoped to the owning user."""

from __future__ import annotations

import base64
import json
from datetime import date, datetime
from typing import Any

import yaml
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.config import BE_ROOT

PERSONA_SEED = BE_ROOT / "db" / "app" / "seed" / "personas.yaml"
DATA_PERIOD = "FY2026 Q3, fiscal weeks 27-39 (2026-08-02 to 2026-10-31)"

SUGGESTIONS = {
    "store_manager": [
        "How did my store do against plan last quarter?",
        "Why did conversion dip in late August, and what does the SOP say I should do?",
        "What's my out-of-stock rate by category, and when do I have to escalate?",
        "What are the rules for service-recovery discounts?",
    ],
    "district_manager": [
        "Which stores need my attention coming out of Q3?",
        "Why is S104's shrink so high, and what does policy require me to do?",
        "Compare labor cost % by store against the standard.",
        "Which stores fall into Tier 3 under the WBR SOP?",
    ],
}


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, (datetime, date)) else v


def _row(r: dict | None) -> dict | None:
    if r is None:
        return None
    return {k: (str(v) if k.endswith("_id") and v is not None else _iso(v)) for k, v in r.items()}


def encode_cursor(ts: datetime, cid: str) -> str:
    return base64.urlsafe_b64encode(json.dumps([ts.isoformat(), cid]).encode()).decode()


def decode_cursor(cursor: str) -> tuple[str, str]:
    ts, cid = json.loads(base64.urlsafe_b64decode(cursor.encode()))
    return ts, cid


MESSAGE_COLS = """m.message_id, m.parent_message_id, m.role, m.content, m.status, m.model, m.stop_reason,
                  m.input_tokens, m.output_tokens, m.latency_ms, m.metadata, m.created_at, m.completed_at"""


class ChatRepository:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool
        self._persona_seed = yaml.safe_load(PERSONA_SEED.read_text())

    # -- users -----------------------------------------------------------------------------
    async def list_users(self) -> list[dict]:
        """Persona tiles for the landing page: who, which persona, which stores, which KPIs."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT u.user_id, u.username, u.display_name, p.persona_code, p.display_name AS persona_name,
                       p.description AS persona_description, p.data_scope_level, t.data_schema,
                       array_agg(DISTINCT a.store_id ORDER BY a.store_id) AS stores,
                       max(a.district_id) AS district_id,
                       (SELECT array_agg(d.kpi_name ORDER BY uk.display_order)
                        FROM app.user_kpis uk JOIN app.kpi_definitions d USING (kpi_id)
                        WHERE uk.user_id = u.user_id AND uk.persona_id = p.persona_id
                          AND uk.kpi_role = 'primary') AS kpis
                FROM app.users u
                JOIN app.tenants t USING (tenant_id)
                JOIN app.user_personas up ON up.user_id = u.user_id AND up.is_default
                JOIN app.personas p ON p.persona_id = up.persona_id
                LEFT JOIN app.user_data_access a ON a.user_id = u.user_id
                WHERE u.is_active GROUP BY u.user_id, u.username, u.display_name, p.persona_id, t.data_schema
                ORDER BY CASE p.data_scope_level WHEN 'DISTRICT' THEN 0 ELSE 1 END, u.username""")).fetchall()
            schema = rows[0]["data_schema"] if rows else "tenant"
            names = {r["store_id"]: r for r in await (await conn.execute(
                f"SELECT store_id, store_name, store_format, city FROM {schema}.dim_store")).fetchall()}
        out = []
        for r in rows:
            d = {k: v for k, v in r.items() if k not in ("user_id", "data_schema")}
            d["store_details"] = [dict(names[s]) for s in r["stores"] if s in names]
            out.append(d)
        return out

    async def get_user(self, username: str) -> dict | None:
        async with self.pool.connection() as conn:
            u = await (await conn.execute("""
                SELECT u.user_id, u.tenant_id, u.username, u.display_name, u.email, u.timezone
                FROM app.users u WHERE u.username = %s AND u.is_active""", (username,))).fetchone()
            if not u:
                return None
            personas = await (await conn.execute("""
                SELECT p.persona_id, p.persona_code, p.display_name, up.is_default
                FROM app.user_personas up JOIN app.personas p USING (persona_id)
                WHERE up.user_id = %s ORDER BY up.is_default DESC, p.persona_code""", (u["user_id"],))).fetchall()
            access = await (await conn.execute("""
                SELECT a.store_id, a.access_level, a.district_id FROM app.user_data_access a
                WHERE a.user_id = %s AND current_date BETWEEN a.valid_from AND COALESCE(a.valid_to, 'infinity')
                ORDER BY a.store_id""", (u["user_id"],))).fetchall()
            schema = (await (await conn.execute(
                "SELECT data_schema FROM app.tenants WHERE tenant_id = %s", (u["tenant_id"],))).fetchone())["data_schema"]
            stores = await (await conn.execute(
                f"SELECT store_id, store_name, store_format, city FROM {schema}.dim_store "
                "WHERE store_id = ANY(%s) ORDER BY store_id", ([a["store_id"] for a in access],))).fetchall()
        out = _row(dict(u))
        out["personas"] = [_row(dict(p)) for p in personas]
        out["default_persona"] = personas[0]["persona_code"] if personas else None
        out["access_level"] = access[0]["access_level"] if access else "STORE"
        out["district_id"] = access[0]["district_id"] if access else None
        out["stores"] = [dict(s) for s in stores]
        return out

    async def pinned_kpis(self, user_id: str, persona_code: str) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT DISTINCT d.kpi_code, d.kpi_name, d.unit, d.direction, uk.display_order
                FROM app.user_kpis uk JOIN app.kpi_definitions d USING (kpi_id)
                JOIN app.personas p ON p.persona_id = uk.persona_id
                WHERE uk.user_id = %s AND p.persona_code = %s AND uk.is_pinned AND uk.is_visible
                ORDER BY uk.display_order""", (user_id, persona_code))).fetchall()
        return [dict(r) for r in rows]

    async def kpi_definitions(self, user_id: str, persona_code: str) -> list[dict]:
        """The user's KPIs with definition, formula, unit, direction and targets (per store when they differ)."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT DISTINCT ON (uk.display_order) d.kpi_code, d.kpi_name, d.description, d.formula, d.unit,
                       d.direction, d.grain, d.evaluate_on, d.source_tables, d.sop_refs, uk.kpi_role, uk.is_pinned,
                       uk.display_order
                FROM app.user_kpis uk JOIN app.kpi_definitions d USING (kpi_id)
                JOIN app.personas p ON p.persona_id = uk.persona_id
                WHERE uk.user_id = %s AND p.persona_code = %s AND uk.is_visible
                ORDER BY uk.display_order""", (user_id, persona_code))).fetchall()
            targets = await (await conn.execute("""
                SELECT kpi_code, store_id, green_threshold, red_threshold FROM app.v_user_kpi_targets
                WHERE user_id = %s AND persona_code = %s ORDER BY kpi_code, store_id""",
                (user_id, persona_code))).fetchall()
        by_kpi: dict[str, list[dict]] = {}
        for t in targets:
            by_kpi.setdefault(t["kpi_code"], []).append(
                {"store_id": t["store_id"], "green": float(t["green_threshold"]), "red": float(t["red_threshold"])})
        out = []
        for r in rows:
            ts = by_kpi.get(r["kpi_code"], [])
            uniform = len({(t["green"], t["red"]) for t in ts}) <= 1
            out.append({**{k: v for k, v in r.items() if k != "display_order"},
                        "unit": "bps" if r["evaluate_on"] == "variance_bps" else r["unit"],
                        "targets": ([{"store_id": None, "green": ts[0]["green"], "red": ts[0]["red"]}] if ts and uniform
                                    else ts)})
        return out

    # -- conversations -----------------------------------------------------------------------
    async def list_conversations(self, user_id: str, limit: int = 20, cursor: str | None = None,
                                 pinned: bool | None = None) -> dict:
        ts, cid = decode_cursor(cursor) if cursor else (None, None)
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT c.conversation_id, c.title, c.is_pinned, c.status, c.created_at, c.last_message_at,
                       p.persona_code, COALESCE(c.last_message_at, c.created_at) AS sort_ts,
                       (SELECT count(*)::int FROM app.conversation_uploads cu JOIN app.user_uploads u USING (upload_id)
                        WHERE cu.conversation_id = c.conversation_id AND u.status <> 'deleted') AS file_count
                FROM app.conversations c JOIN app.personas p USING (persona_id)
                WHERE c.user_id = %(u)s AND c.status = 'active'
                  AND (%(pin)s::boolean IS NULL OR c.is_pinned = %(pin)s::boolean)
                  AND (%(ts)s::timestamptz IS NULL
                       OR (COALESCE(c.last_message_at, c.created_at), c.conversation_id) < (%(ts)s::timestamptz, %(cid)s::uuid))
                ORDER BY sort_ts DESC, c.conversation_id DESC
                LIMIT %(lim)s""", {"u": user_id, "ts": ts, "cid": cid, "lim": limit + 1, "pin": pinned})).fetchall()
        more = len(rows) > limit
        rows = rows[:limit]
        nxt = encode_cursor(rows[-1]["sort_ts"], str(rows[-1]["conversation_id"])) if more and rows else None
        return {"items": [_row({k: v for k, v in r.items() if k != "sort_ts"}) for r in rows], "next_cursor": nxt}

    async def create_conversation(self, user: dict, persona_code: str) -> dict:
        persona = next((p for p in user["personas"] if p["persona_code"] == persona_code), None)
        if not persona:
            raise PermissionError(f"user does not hold persona {persona_code}")
        prompt, version = await self._render_system_prompt(user, persona_code)
        async with self.pool.connection() as conn, conn.transaction():
            c = await (await conn.execute("""
                INSERT INTO app.conversations (tenant_id, user_id, persona_id, metadata)
                VALUES (%s, %s, %s, %s) RETURNING conversation_id, title, created_at, last_message_at,
                                                  is_pinned, status""",
                (user["tenant_id"], user["user_id"], persona["persona_id"], Jsonb({"client": "web"})))).fetchone()
            await conn.execute("""
                INSERT INTO app.messages (conversation_id, parent_message_id, role, content, metadata)
                VALUES (%s, NULL, 'system', %s, %s)""",
                (c["conversation_id"], Jsonb([{"type": "text", "text": prompt}]),
                 Jsonb({"persona_code": persona_code, "system_prompt_version": version,
                        "data_scope": [s["store_id"] for s in user["stores"]]})))
        return {**_row(dict(c)), "persona_code": persona_code, "file_count": 0}

    async def _render_system_prompt(self, user: dict, persona_code: str) -> tuple[str, int]:
        async with self.pool.connection() as conn:
            p = await (await conn.execute("""
                SELECT display_name, system_prompt, system_prompt_version FROM app.personas
                WHERE persona_code = %s AND tenant_id = %s""", (persona_code, user["tenant_id"]))).fetchone()
            kpis = await (await conn.execute("""
                SELECT string_agg(d.kpi_code || ' ' || d.kpi_name, '; ' ORDER BY uk.display_order) AS k
                FROM app.user_kpis uk JOIN app.kpi_definitions d USING (kpi_id)
                JOIN app.personas pp ON pp.persona_id = uk.persona_id
                WHERE uk.user_id = %s AND pp.persona_code = %s AND uk.kpi_role = 'primary'""",
                (user["user_id"], persona_code))).fetchone()
        stores = user["stores"]
        scope = (f"{stores[0]['store_id']} {stores[0]['store_name']}" if len(stores) == 1 else
                 f"the Puget Sound district ({user.get('district_id') or 'D10'}: "
                 f"{', '.join(s['store_id'] for s in stores)})")
        prompt = p["system_prompt"].format(
            user_display_name=user["display_name"], persona_name=p["display_name"], store_scope=scope,
            kpi_list=kpis["k"] or "-", data_period=DATA_PERIOD, today=date.today().isoformat(),
            sop_list=", ".join(self._persona_seed.get("sops", {}).get(persona_code, [])))
        return prompt, p["system_prompt_version"]

    async def get_conversation(self, conversation_id: str, user_id: str) -> dict | None:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                SELECT c.conversation_id, c.title, c.title_source, c.status, c.is_pinned, c.created_at,
                       c.last_message_at, c.current_leaf_message_id, p.persona_code,
                       (SELECT role FROM app.messages m WHERE m.message_id = c.current_leaf_message_id) AS leaf_role,
                       (SELECT parent_message_id FROM app.messages m WHERE m.message_id = c.current_leaf_message_id) AS leaf_parent_id
                FROM app.conversations c JOIN app.personas p USING (persona_id)
                WHERE c.conversation_id = %s AND c.user_id = %s AND c.status <> 'deleted'""",
                (conversation_id, user_id))).fetchone()
        return _row(dict(r)) if r else None

    async def update_conversation(self, conversation_id: str, user_id: str, *, title: str | None = None,
                                  is_pinned: bool | None = None, status: str | None = None) -> dict | None:
        sets, params = [], {"cid": conversation_id, "u": user_id}
        if title is not None:
            sets.append("title = %(title)s, title_source = 'user'")
            params["title"] = title.strip()[:200]
        if is_pinned is not None:
            sets.append("is_pinned = %(pin)s")
            params["pin"] = is_pinned
        if status == "archived":
            sets.append("status = 'archived', archived_at = now()")
        elif status == "deleted":
            sets.append("status = 'deleted', deleted_at = now()")
        elif status == "active":
            sets.append("status = 'active', archived_at = NULL")
        if not sets:
            return await self.get_conversation(conversation_id, user_id)
        async with self.pool.connection() as conn:
            r = await (await conn.execute(
                f"UPDATE app.conversations SET {', '.join(sets)} WHERE conversation_id = %(cid)s AND user_id = %(u)s "
                "RETURNING conversation_id", params)).fetchone()
        return {"conversation_id": str(r["conversation_id"])} if r else None

    async def set_title(self, conversation_id: str, title: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE app.conversations SET title = %s, title_source = 'auto' "
                               "WHERE conversation_id = %s AND title IS NULL", (title[:200], conversation_id))

    # -- messages ----------------------------------------------------------------------------
    async def messages_page(self, conversation_id: str, limit: int = 30, before_depth: int | None = None) -> dict:
        """Active branch, newest page first-loaded; older pages via before_depth (lazy load upward)."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT t.depth, t.message_id, t.parent_message_id, t.role, t.content, t.status, t.model,
                       t.created_at, t.sibling_index, t.sibling_count, m.metadata, m.latency_ms,
                       m.input_tokens, m.output_tokens
                FROM app.get_thread(%s) t JOIN app.messages m USING (message_id)
                WHERE t.role <> 'system' AND (%s::int IS NULL OR t.depth < %s::int)
                ORDER BY t.depth DESC LIMIT %s""", (conversation_id, before_depth, before_depth, limit + 1))).fetchall()
        more = len(rows) > limit
        rows = list(reversed(rows[:limit]))
        return {"items": [_row(dict(r)) for r in rows],
                "has_more": more, "next_before": rows[0]["depth"] if more and rows else None}

    async def insert_message(self, conversation_id: str, parent_id: str, role: str, content: list[dict],
                             status: str = "complete", model: str | None = None, metadata: dict | None = None) -> dict:
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                INSERT INTO app.messages AS m (conversation_id, parent_message_id, role, content, status, model, metadata,
                                               completed_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, CASE WHEN %s = 'complete' THEN clock_timestamp() END)
                RETURNING {MESSAGE_COLS}""",
                (conversation_id, parent_id, role, Jsonb(content), status, model, Jsonb(metadata or {}), status))).fetchone()
        return _row(dict(r))

    async def complete_message(self, message_id: str, content: list[dict], *, status: str, model: str | None,
                               stop_reason: str | None, usage: dict, latency_ms: int, metadata: dict,
                               error: dict | None = None) -> dict:
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                UPDATE app.messages AS m SET content = %s, status = %s, model = %s, stop_reason = %s,
                       input_tokens = %s, output_tokens = %s, latency_ms = %s, error = %s,
                       metadata = m.metadata || %s, completed_at = clock_timestamp()
                WHERE message_id = %s RETURNING {MESSAGE_COLS}""",
                (Jsonb(content), status, model, stop_reason, usage.get("input_tokens"), usage.get("output_tokens"),
                 latency_ms, Jsonb(error) if error else None, Jsonb(metadata), message_id))).fetchone()
        return _row(dict(r))

    async def insert_tool_calls(self, message_id: str, calls: list[dict]) -> None:
        if not calls:
            return
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.executemany("""
                INSERT INTO app.tool_calls (message_id, tool_use_id, tool_name, agent_name, a2a_task_id, input, output,
                                            status, sql_text, row_count, data_scope, duration_ms, error_message)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (message_id, tool_use_id) DO NOTHING""",
                [(message_id, c["tool_use_id"], c["tool_name"], c.get("agent_name", "copilot"), c.get("a2a_task_id"),
                  Jsonb(c.get("input", {})), Jsonb(c.get("output")) if c.get("output") is not None else None,
                  c.get("status", "success"), c.get("sql_text"), c.get("row_count"), c.get("data_scope", []),
                  c.get("duration_ms"), c.get("error_message")) for c in calls])

    def persona_sops(self, persona_code: str) -> list[str]:
        return self._persona_seed.get("sops", {}).get(persona_code, [])

    async def merge_metadata(self, message_id: str, patch: dict) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE app.messages SET metadata = metadata || %s WHERE message_id = %s",
                               (Jsonb(patch), message_id))

    async def trace_id_for(self, message_id: str) -> str | None:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("SELECT metadata->>'trace_id' AS t FROM app.messages WHERE message_id = %s",
                                          (message_id,))).fetchone()
        return r["t"] if r else None

    async def tool_calls_for(self, message_id: str, user_id: str) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT t.agent_name, t.tool_name, t.tool_use_id, t.input, t.status, t.sql_text, t.row_count,
                       t.data_scope, t.duration_ms, t.error_message, t.created_at
                FROM app.tool_calls t JOIN app.messages m USING (message_id)
                JOIN app.conversations c USING (conversation_id)
                WHERE t.message_id = %s AND c.user_id = %s ORDER BY t.created_at""", (message_id, user_id))).fetchall()
        return [_row(dict(r)) for r in rows]

    async def add_feedback(self, message_id: str, user_id: str, rating: int, reasons: list[str],
                           comment: str | None) -> bool:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                INSERT INTO app.message_feedback (message_id, user_id, rating, reasons, comment)
                SELECT m.message_id, %s, %s, %s, %s FROM app.messages m JOIN app.conversations c USING (conversation_id)
                WHERE m.message_id = %s AND c.user_id = %s AND m.role = 'assistant'
                ON CONFLICT (message_id, user_id) DO UPDATE SET rating = EXCLUDED.rating, reasons = EXCLUDED.reasons,
                    comment = EXCLUDED.comment, created_at = now()
                RETURNING 1""", (user_id, rating, reasons, comment, message_id, user_id))).fetchone()
        return bool(r)
