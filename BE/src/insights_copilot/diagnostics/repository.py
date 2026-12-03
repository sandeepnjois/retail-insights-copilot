"""The driver-tree registry (app.driver_trees, app.driver_tree_personas, app.driver_tree_events) and its checks."""

from __future__ import annotations

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from insights_copilot.diagnostics import engine
from insights_copilot.diagnostics.engine import Diagnoser, Words
from insights_copilot.diagnostics.tree import DriverTree, tree_definition
from insights_copilot.security.sql_guard import SqlRejected, check_sql
from insights_copilot.usecase import usecase

COLS = """t.tree_id::text, t.tree_key, t.name, t.description, t.kpi_codes, t.version, t.origin, t.enabled,
          t.created_at, t.updated_at"""


def _personas_sql(alias: str = "t") -> str:
    return f"""COALESCE((SELECT array_agg(p.persona_code ORDER BY p.persona_code) FROM app.driver_tree_personas tp
                         JOIN app.personas p USING (persona_id) WHERE tp.tree_id = {alias}.tree_id), '{{}}')
               AS personas"""


def tree_queries(tree: DriverTree) -> list[str]:
    """Every query the engine can send for this tree (base and per-dimension), for the SQL guard and dry runs."""
    d = Diagnoser(tree, None, [])          # type: ignore[arg-type] - only builds SQL here
    out = []
    for name, src in tree.sources.items():
        if not d.aliases[name]:
            continue
        out.append(d.sql(name, 1, 2))
        out += [d.sql(name, 1, 2, dim) for dim in src.dimensions]
    return out


def check_tree_sql(tree: DriverTree, allowed_tables: set[str]) -> list[str]:
    """SQL guard over every query the tree produces. Returns the problems (empty = fine)."""
    problems = []
    for q in tree_queries(tree):
        try:
            check_sql(q, allowed_tables)
        except SqlRejected as e:
            problems.append(f"{e} -- in: {q[:300]}")
    return problems


class TreeRegistry:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def tenant_of(self, user_id: str) -> str:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("SELECT tenant_id::text FROM app.users WHERE user_id = %s",
                                          (user_id,))).fetchone()
        if not r:
            raise PermissionError("unknown user")
        return r["tenant_id"]

    async def tenant_tables(self) -> set[str]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'tenant' AND c.relkind IN ('r', 'v') AND c.relname NOT LIKE 'kb\\_%%'""")).fetchall()
        return {r["relname"] for r in rows}

    async def dry_run(self, tree: DriverTree) -> list[str]:
        """Run every query of the tree with LIMIT 0 in a read-only transaction: catches unknown columns / joins."""
        problems = []
        async with self.pool.connection() as conn:
            for q in tree_queries(tree):
                try:
                    async with conn.transaction():
                        await conn.execute("SET TRANSACTION READ ONLY")
                        await conn.execute("SELECT set_config('search_path', 'tenant, public', true)")
                        await conn.execute(f"SELECT * FROM ({q}) q LIMIT 0")
                except Exception as e:  # noqa: BLE001 - reported to the admin, not raised
                    msg = getattr(getattr(e, "diag", None), "message_primary", None) or str(e)
                    problems.append(f"{msg} -- in: {q[:300]}")
        return problems

    # -- reads -----------------------------------------------------------------------------------------------------
    async def list(self, tenant_id: str) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {COLS}, {_personas_sql()}, u.runs, u.answers, u.errors, u.avg_ms, u.thumbs_up, u.thumbs_down,
                       u.last_used_at
                FROM app.driver_trees t LEFT JOIN app.v_driver_tree_usage u USING (tree_id)
                WHERE t.tenant_id = %s ORDER BY t.enabled DESC, t.name""", (tenant_id,))).fetchall()
        return [dict(r) for r in rows]

    async def get(self, tenant_id: str, tree_id: str) -> dict | None:
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                SELECT {COLS}, t.definition, {_personas_sql()}
                FROM app.driver_trees t WHERE t.tenant_id = %s AND t.tree_id = %s""", (tenant_id, tree_id))).fetchone()
        return dict(r) if r else None

    async def available(self, tenant_id: str, persona: str) -> list[dict]:
        """Enabled trees granted to a persona: what the Diagnostic Analyst may walk for this user."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {COLS}, t.definition
                FROM app.driver_trees t
                JOIN app.driver_tree_personas tp ON tp.tree_id = t.tree_id
                JOIN app.personas p ON p.persona_id = tp.persona_id AND p.persona_code = %s
                WHERE t.tenant_id = %s AND t.enabled ORDER BY t.name""", (persona, tenant_id))).fetchall()
        return [dict(r) for r in rows]

    async def available_for_user(self, user_id: str, persona: str) -> list[dict]:
        return await self.available(await self.tenant_of(user_id), persona)

    async def personas(self, tenant_id: str) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(
                "SELECT persona_code, display_name FROM app.personas WHERE tenant_id = %s AND is_active "
                "ORDER BY display_name", (tenant_id,))).fetchall()
        return [dict(r) for r in rows]

    async def events(self, tree_id: str, limit: int = 30) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT e.action, e.detail, e.created_at, u.display_name AS actor
                FROM app.driver_tree_events e LEFT JOIN app.users u ON u.user_id = e.actor
                WHERE e.tree_id = %s ORDER BY e.created_at DESC, e.event_id DESC LIMIT %s""",
                (tree_id, limit))).fetchall()
        return [dict(r) for r in rows]

    async def recent_runs(self, tree_key: str, limit: int = 10) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT tc.message_id::text, tc.input, tc.status, tc.duration_ms, tc.error_message, tc.created_at,
                       t.username, t.persona_code, t.question, t.feedback_rating
                FROM app.tool_calls tc LEFT JOIN app.v_chat_turns t ON t.message_id = tc.message_id
                WHERE tc.tool_name = 'diagnose' AND tc.input->>'tree_key' = %s
                ORDER BY tc.created_at DESC LIMIT %s""", (tree_key, limit))).fetchall()
        return [dict(r) for r in rows]

    # -- writes ----------------------------------------------------------------------------------------------------
    async def save_definition(self, tenant_id: str, tree_id: str, tree: DriverTree, actor: str) -> int:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                UPDATE app.driver_trees SET definition = %s, name = %s, description = %s, kpi_codes = %s,
                       version = version + 1, origin = 'admin', updated_by = %s
                WHERE tenant_id = %s AND tree_id = %s RETURNING version""",
                (Jsonb(tree_definition(tree)), tree.name, tree.description, tree.kpis,
                 actor, tenant_id, tree_id))).fetchone()
            await conn.execute("INSERT INTO app.driver_tree_events (tree_id, action, detail, actor) VALUES (%s, 'edited', %s, %s)",
                               (tree_id, Jsonb({"version": r["version"]}), actor))
        return r["version"]

    async def set_enabled(self, tenant_id: str, tree_id: str, enabled: bool, actor: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE app.driver_trees SET enabled = %s, updated_by = %s WHERE tenant_id = %s AND tree_id = %s",
                               (enabled, actor, tenant_id, tree_id))
            await conn.execute("INSERT INTO app.driver_tree_events (tree_id, action, actor) VALUES (%s, %s, %s)",
                               (tree_id, "enabled" if enabled else "disabled", actor))

    async def set_personas(self, tenant_id: str, tree_id: str, codes: list[str], actor: str) -> list[str]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(
                "SELECT persona_id, persona_code FROM app.personas WHERE tenant_id = %s AND persona_code = ANY(%s)",
                (tenant_id, codes))).fetchall()
            await conn.execute("DELETE FROM app.driver_tree_personas WHERE tree_id = %s", (tree_id,))
            for r in rows:
                await conn.execute("INSERT INTO app.driver_tree_personas (tree_id, persona_id) VALUES (%s, %s)",
                                   (tree_id, r["persona_id"]))
            granted = sorted(r["persona_code"] for r in rows)
            await conn.execute("INSERT INTO app.driver_tree_events (tree_id, action, detail, actor) VALUES (%s, 'personas', %s, %s)",
                               (tree_id, Jsonb({"personas": granted}), actor))
        return granted


def usecase_words() -> Words:
    """The engine's label words from the use-case pack (what a period and a scope unit are called)."""
    uc = usecase()
    engine.CURRENCY = uc.currency_symbol
    return Words(period=uc.period.name, periods=uc.period.names, unit=uc.scope.unit, units=uc.scope.units,
                 column=uc.period.column)
