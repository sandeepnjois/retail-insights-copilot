"""The model registry (app.models, app.model_personas, app.model_events) and its usage view."""

from __future__ import annotations

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

LIST_COLS = """m.model_id::text, m.model_key, m.name, m.description, m.kind, m.protocol, m.endpoint_url,
               m.auth_secret_ref, m.timeout_ms, m.input_schema, m.scope_input, m.examples, m.model_version,
               m.enabled, m.health_status, m.health_checked_at, m.health_latency_ms, m.health_error,
               m.created_at, m.updated_at"""
EDITABLE = ("name", "description", "kind", "protocol", "endpoint_url", "auth_secret_ref", "timeout_ms",
            "input_schema", "scope_input", "examples", "model_version", "descriptor")
JSON_COLS = ("input_schema", "descriptor")


def _personas_sql(alias: str = "m") -> str:
    return f"""COALESCE((SELECT array_agg(p.persona_code ORDER BY p.persona_code) FROM app.model_personas mp
                         JOIN app.personas p USING (persona_id) WHERE mp.model_id = {alias}.model_id), '{{}}')
               AS personas"""


def _val(col: str, v):
    return Jsonb(v) if col in JSON_COLS and v is not None else v


class ModelRegistry:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def tenant_of(self, user_id: str) -> str:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("SELECT tenant_id::text FROM app.users WHERE user_id = %s",
                                          (user_id,))).fetchone()
        if not r:
            raise PermissionError("unknown user")
        return r["tenant_id"]

    async def personas(self, tenant_id: str) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(
                "SELECT persona_code, display_name FROM app.personas WHERE tenant_id = %s AND is_active "
                "ORDER BY display_name", (tenant_id,))).fetchall()
        return [dict(r) for r in rows]

    # -- reads ---------------------------------------------------------------------------------
    async def list(self, tenant_id: str) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {LIST_COLS}, {_personas_sql()}, u.runs, u.answers, u.errors, u.avg_ms, u.thumbs_up,
                       u.thumbs_down, u.last_used_at
                FROM app.models m LEFT JOIN app.v_model_usage u USING (model_id)
                WHERE m.tenant_id = %s ORDER BY m.enabled DESC, m.name""", (tenant_id,))).fetchall()
        return [dict(r) for r in rows]

    async def get(self, tenant_id: str, model_id: str) -> dict | None:
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                SELECT {LIST_COLS}, m.descriptor, {_personas_sql()}
                FROM app.models m WHERE m.tenant_id = %s AND m.model_id = %s""", (tenant_id, model_id))).fetchone()
        return dict(r) if r else None

    async def available(self, tenant_id: str, persona: str) -> list[dict]:
        """Enabled models granted to a persona: what the Scenario Analyst may run for this user."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {LIST_COLS}, m.descriptor
                FROM app.models m
                JOIN app.model_personas mp ON mp.model_id = m.model_id
                JOIN app.personas p ON p.persona_id = mp.persona_id AND p.persona_code = %s
                WHERE m.tenant_id = %s AND m.enabled ORDER BY m.kind, m.name""", (persona, tenant_id))).fetchall()
        return [dict(r) for r in rows]

    async def available_for_user(self, user_id: str, persona: str) -> list[dict]:
        return await self.available(await self.tenant_of(user_id), persona)

    async def events(self, model_id: str, limit: int = 30) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT e.action, e.detail, e.created_at, u.display_name AS actor
                FROM app.model_events e LEFT JOIN app.users u ON u.user_id = e.actor
                WHERE e.model_id = %s ORDER BY e.created_at DESC, e.event_id DESC LIMIT %s""",
                (model_id, limit))).fetchall()
        return [dict(r) for r in rows]

    async def recent_runs(self, model_key: str, limit: int = 10) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT tc.message_id::text, tc.input, tc.status, tc.duration_ms, tc.error_message, tc.created_at,
                       t.username, t.persona_code, t.question, t.feedback_rating
                FROM app.tool_calls tc LEFT JOIN app.v_chat_turns t ON t.message_id = tc.message_id
                WHERE tc.tool_name = 'run_model' AND tc.input->>'model_key' = %s
                ORDER BY tc.created_at DESC LIMIT %s""", (model_key, limit))).fetchall()
        return [dict(r) for r in rows]

    # -- writes --------------------------------------------------------------------------------
    async def _event(self, conn, model_id: str, action: str, actor: str | None, detail: dict | None = None) -> None:
        await conn.execute("INSERT INTO app.model_events (model_id, action, detail, actor) VALUES (%s, %s, %s, %s)",
                           (model_id, action, Jsonb(detail or {}), actor))

    async def _set_personas(self, conn, tenant_id: str, model_id: str, personas: list[str]) -> None:
        await conn.execute("DELETE FROM app.model_personas WHERE model_id = %s", (model_id,))
        if personas:
            await conn.execute("""
                INSERT INTO app.model_personas (model_id, persona_id)
                SELECT %s, persona_id FROM app.personas WHERE tenant_id = %s AND persona_code = ANY(%s)""",
                (model_id, tenant_id, personas))

    async def create(self, tenant_id: str, fields: dict, personas: list[str], enabled: bool, actor: str | None) -> str:
        cols = ["model_key", *[c for c in EDITABLE if c in fields]]
        async with self.pool.connection() as conn, conn.transaction():
            r = await (await conn.execute(
                f"INSERT INTO app.models (tenant_id, enabled, created_by, {', '.join(cols)}) "
                f"VALUES (%s, %s, %s, {', '.join(['%s'] * len(cols))}) RETURNING model_id::text",
                (tenant_id, enabled, actor, *[_val(c, fields[c]) for c in cols]))).fetchone()
            mid = r["model_id"]
            await self._set_personas(conn, tenant_id, mid, personas)
            await self._event(conn, mid, "registered", actor, {"endpoint_url": fields.get("endpoint_url"),
                                                               "protocol": fields.get("protocol"),
                                                               "version": fields.get("model_version"),
                                                               "personas": personas, "enabled": enabled})
        return mid

    async def update(self, model_id: str, fields: dict, actor: str | None, action: str = "updated") -> None:
        cols = [c for c in EDITABLE if c in fields]
        if not cols:
            return
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute(f"UPDATE app.models SET {', '.join(f'{c} = %s' for c in cols)} WHERE model_id = %s",
                               (*[_val(c, fields[c]) for c in cols], model_id))
            await self._event(conn, model_id, action, actor,
                              {"fields": cols, **({"version": fields["model_version"]}
                                                  if "model_version" in fields else {})})

    async def set_enabled(self, model_id: str, enabled: bool, actor: str | None) -> None:
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute("UPDATE app.models SET enabled = %s WHERE model_id = %s", (enabled, model_id))
            await self._event(conn, model_id, "enabled" if enabled else "disabled", actor)

    async def set_personas(self, tenant_id: str, model_id: str, personas: list[str], actor: str | None) -> None:
        async with self.pool.connection() as conn, conn.transaction():
            await self._set_personas(conn, tenant_id, model_id, personas)
            await self._event(conn, model_id, "personas", actor, {"personas": personas})

    async def record_health(self, model_id: str, status: str, latency_ms: int | None, error: str | None,
                            version: str | None) -> None:
        """Store a health check; a version the endpoint now reports differently is logged as an event."""
        async with self.pool.connection() as conn, conn.transaction():
            r = await (await conn.execute(
                "SELECT model_version FROM app.models WHERE model_id = %s FOR UPDATE", (model_id,))).fetchone()
            await conn.execute("""UPDATE app.models SET health_status = %s, health_latency_ms = %s, health_error = %s,
                                  health_checked_at = now() WHERE model_id = %s""",
                               (status, latency_ms, (error or None) and error[:1000], model_id))
            if r and version and r["model_version"] and version != r["model_version"]:
                await self._event(conn, model_id, "version_changed", None,
                                  {"registered": r["model_version"], "reported": version})

    async def delete(self, model_id: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("DELETE FROM app.models WHERE model_id = %s", (model_id,))
