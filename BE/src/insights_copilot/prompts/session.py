"""Session context: the prompt variables for one signed-in user, built at sign-in and kept in Redis.

    POST /api/session (sign-in) ─► build: use-case profile (usecase.yaml)
                                        + persona (app.personas: name, description, guidance, ...)
                                        + the user (name, data scope, KPIs, knowledge sources)
                                  ─► SET session:{user_id}:{persona}:context  (JSON, TTL)
    each chat turn ─► get (sliding TTL; rebuilt from Postgres on a miss, so an expired key never fails a turn)
                   ─► prompt_vars(ctx, agent) = shared vars + that agent's vars + per-call values
                   ─► the orchestrator renders its own prompt and sends each agent its variables over A2A

Nothing here is specific to a use case: which variables exist, and their values, come from the profile
and the database. `today` is never cached (a session can outlive midnight); callers add it.

Key layout (JSON string):
    {"user_id", "username", "persona", "built_at", "usecase",
     "vars":   {assistant_name, organization_name, user_display_name, persona_name, data_scope, kpi_list, ...},
     "agents": {"orchestrator": {...}, "data_analyst": {...}, ...},
     "starter_questions": [...]}
"""

from __future__ import annotations

import json
import time
from datetime import date

from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from insights_copilot.accounts.preferences import (
    PreferenceRepository,
    focus_of,
    prompt_text,
    scope_items,
)
from insights_copilot.config import settings
from insights_copilot.usecase import UseCase, usecase


def prompt_vars(ctx: dict, agent: str, **extra) -> dict[str, str]:
    """Variables for one agent's prompt: shared, then that agent's own, then per-call values."""
    return {**(ctx.get("vars") or {}), **((ctx.get("agents") or {}).get(agent) or {}),
            "today": date.today().isoformat(), **{k: v for k, v in extra.items() if v is not None}}


def fallback_vars(user: dict) -> dict[str, str]:
    """Minimal variables when an agent is called without a session context (e.g. by a script)."""
    ids = user.get("scope") or []          # the agent-facing user carries scope unit ids
    return {"user_display_name": user.get("display_name", "the user"),
            "persona_name": str(user.get("persona", "")).replace("_", " "),
            "data_scope": ", ".join(map(str, ids)) or "no data", "today": date.today().isoformat()}


class SessionContextStore:
    def __init__(self, redis: Redis, pool: AsyncConnectionPool, profile: UseCase | None = None):
        self.redis, self.pool = redis, pool
        self.profile = profile or usecase()
        self.ttl = settings().session_context_ttl_seconds

    @staticmethod
    def key(user_id: str, persona: str) -> str:
        return f"session:{user_id}:{persona}:context"

    async def build(self, user: dict, persona: str) -> dict:
        async with self.pool.connection() as conn:
            p = await (await conn.execute("""
                SELECT p.display_name, p.description, p.guidance, p.data_scope_level, p.review_cadence,
                       p.starter_questions, p.knowledge_refs, t.tenant_name
                FROM app.personas p JOIN app.tenants t USING (tenant_id)
                WHERE p.persona_code = %s AND p.tenant_id = %s""", (persona, user["tenant_id"]))).fetchone()
            if not p:
                raise LookupError(f"persona {persona} not found")
            kpis = await (await conn.execute("""
                SELECT d.kpi_code, d.kpi_name FROM app.user_kpis uk JOIN app.kpi_definitions d USING (kpi_id)
                JOIN app.personas pp ON pp.persona_id = uk.persona_id
                WHERE uk.user_id = %s AND pp.persona_code = %s AND uk.kpi_role = 'primary'
                ORDER BY uk.display_order""", (user["user_id"], persona))).fetchall()
            prefs = await PreferenceRepository(self.pool).get(user["user_id"])
            catalog = await (await conn.execute("""
                SELECT kpi_code, kpi_name FROM app.kpi_definitions WHERE tenant_id = %s AND is_active
                ORDER BY kpi_code""", (user["tenant_id"],))).fetchall()
        uc, items = self.profile, user.get("scope") or []
        shared = uc.context
        variables = {
            **shared,
            "organization_name": shared.get("organization_name") or p["tenant_name"],
            "user_display_name": user["display_name"],
            "persona_name": p["display_name"],
            "persona_description": (p["description"] or "").strip(),
            "persona_guidance": (p["guidance"] or "").strip(),
            "review_cadence": p["review_cadence"] or "",
            "scope_level": (p["data_scope_level"] or "").lower(),
            "data_scope": uc.scope_label(items),
            "data_scope_ids": ", ".join(s["id"] for s in items) or "none",
            "kpi_list": "; ".join(f"{k['kpi_code']} {k['kpi_name']}" for k in kpis) or "-",
            "kpi_catalog": "\n".join(f"- {k['kpi_code']} {k['kpi_name']}" for k in catalog) or "(none)",
            "knowledge_list": ", ".join(p["knowledge_refs"] or []) or "none",
            # the user's settings (accounts/preferences.py): answer style, number format, focus, custom instructions
            "user_preferences": prompt_text(prefs, scope_items(items), shared.get("scope_unit") or "items"),
        }
        return {"user_id": user["user_id"], "username": user.get("username"), "persona": persona,
                "built_at": int(time.time()), "usecase": uc.path.name, "vars": variables,
                "agents": uc.all_agent_vars(), "starter_questions": list(p["starter_questions"] or []),
                # Settings > default focus: applied by the orchestrator to questions that name no part of the scope
                "focus": focus_of(prefs, scope_items(items)), "scope_items": scope_items(items)}

    async def warm(self, user: dict, persona: str) -> dict:
        """Sign-in: (re)build the context and store it with a fresh TTL."""
        ctx = await self.build(user, persona)
        await self.redis.set(self.key(user["user_id"], persona), json.dumps(ctx), ex=self.ttl)
        return ctx

    async def get(self, user: dict, persona: str) -> tuple[dict, str]:
        """Runtime read: (context, 'cache' | 'rebuilt'). Sliding TTL on a hit; rebuilt on a miss."""
        k = self.key(user["user_id"], persona)
        async with self.redis.pipeline(transaction=True) as p:
            p.get(k).expire(k, self.ttl)
            raw, _ = await p.execute()
        if raw:
            return json.loads(raw), "cache"
        return await self.warm(user, persona), "rebuilt"

    async def clear(self, user_id: str) -> int:
        """Sign-out: drop every persona context of this user."""
        keys = [k async for k in self.redis.scan_iter(match=f"session:{user_id}:*:context")]
        return await self.redis.delete(*keys) if keys else 0

    async def clear_all(self) -> int:
        """After a profile or persona change: everyone's context is rebuilt on their next turn."""
        keys = [k async for k in self.redis.scan_iter(match="session:*:context")]
        return await self.redis.delete(*keys) if keys else 0
