"""SQL for alerts: rules, events (the in-app notifications), deliveries, the audit log and the owner's settings."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

RULE_COLS = """r.rule_id::text, r.tenant_id::text, r.user_id::text, r.persona_code, r.name, r.kpi_id::text,
    r.condition, r.threshold::float AS threshold, r.change_basis, r.statuses, r.scope_ids, r.combine, r.window_periods,
    r.cadence, r.channels, r.enabled, r.version, r.origin, r.request_text, r.source_message_id::text, r.next_run_at,
    r.last_run_at, r.last_status, r.last_result, r.last_error, r.fired_count, r.last_fired_at, r.created_at,
    r.updated_at, d.kpi_code, d.kpi_name, d.unit, d.direction, d.evaluate_on"""
EVENT_COLS = """e.event_id::text, e.rule_id::text, e.user_id::text, e.rule_version, e.period_key, e.breach_key, e.title,
    e.message, e.breaches, e.detail, e.diagnosis, e.conversation_id::text, e.fired_at, e.read_at, e.dismissed_at"""


class AlertRepository:
    """Postgres access for alerts: rules, events, deliveries and the change log (app.alert_*)."""
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    # -- owners and KPIs -----------------------------------------------------------------------------------------
    async def owner(self, user_id: str) -> dict | None:
        """The workspace and the person behind it: their timezone, email and notification settings (account row)."""
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                SELECT u.user_id::text, u.tenant_id::text, u.username, u.display_name,
                       COALESCE(a.timezone, u.timezone) AS timezone, COALESCE(a.email, u.email) AS email,
                       COALESCE(a.user_id, u.user_id)::text AS account_id, t.data_schema,
                       COALESCE(p.alert_email, true) AS alert_email, p.alert_chat_webhook,
                       p.quiet_hours_start, p.quiet_hours_end
                FROM app.users u JOIN app.tenants t USING (tenant_id)
                LEFT JOIN app.users a ON a.user_id = u.account_user_id
                LEFT JOIN app.user_preferences p ON p.user_id = COALESCE(u.account_user_id, u.user_id)
                WHERE u.user_id = %s""", (user_id,))).fetchone()
        return dict(r) if r else None

    async def kpi(self, tenant_id: str, code: str) -> dict | None:
        """A governed KPI by code (what a rule can watch), or None."""
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                SELECT kpi_id::text, kpi_code, kpi_name, unit, direction, evaluate_on, description
                FROM app.kpi_definitions WHERE tenant_id = %s AND kpi_code = %s AND is_active""",
                (tenant_id, code.upper()))).fetchone()
        return dict(r) if r else None

    async def kpis(self, user_id: str, persona: str) -> list[dict]:
        """KPIs an alert can watch: the user's own (scorecard first), then the rest of the active catalog."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT d.kpi_code, d.kpi_name, d.unit, d.direction, d.description,
                       min(v.display_order) AS display_order, bool_or(v.kpi_id IS NOT NULL) AS mine
                FROM app.kpi_definitions d
                JOIN app.users u ON u.user_id = %s AND u.tenant_id = d.tenant_id
                LEFT JOIN app.v_user_kpi_targets v ON v.kpi_id = d.kpi_id AND v.user_id = u.user_id
                     AND v.persona_code = %s
                WHERE d.is_active
                GROUP BY d.kpi_id ORDER BY bool_or(v.kpi_id IS NOT NULL) DESC, min(v.display_order), d.kpi_code""",
                (user_id, persona))).fetchall()
        return [dict(r) for r in rows]

    # -- rules ---------------------------------------------------------------------------------------------------
    async def rules(self, user_id: str) -> list[dict]:
        """A workspace's alerts, newest first, with their last result."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {RULE_COLS} FROM app.alert_rules r JOIN app.kpi_definitions d USING (kpi_id)
                WHERE r.user_id = %s ORDER BY r.created_at DESC""", (user_id,))).fetchall()
        return [dict(r) for r in rows]

    async def rule(self, rule_id: str, user_id: str | None = None) -> dict | None:
        """One rule (only the owner's when user_id is given)."""
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                SELECT {RULE_COLS} FROM app.alert_rules r JOIN app.kpi_definitions d USING (kpi_id)
                WHERE r.rule_id = %s AND (%s::uuid IS NULL OR r.user_id = %s::uuid)""",
                (rule_id, user_id, user_id))).fetchone()
        return dict(r) if r else None

    async def count(self, user_id: str) -> int:
        """How many alerts a workspace has (capped by ALERTS_PER_USER)."""
        async with self.pool.connection() as conn:
            r = await (await conn.execute("SELECT count(*) AS n FROM app.alert_rules WHERE user_id = %s",
                                          (user_id,))).fetchone()
        return int(r["n"])

    async def insert(self, owner: dict, persona: str, rule: dict, *, origin: str, request_text: str | None,
                     message_id: str | None, actor: str | None) -> str:
        """Store a new compiled rule and its 'created' audit row; returns the rule id."""
        async with self.pool.connection() as conn, conn.transaction():
            r = await (await conn.execute("""
                INSERT INTO app.alert_rules (tenant_id, user_id, persona_code, name, kpi_id, condition, threshold,
                       change_basis, statuses, scope_ids, combine, window_periods, cadence, channels, origin,
                       request_text, source_message_id, created_by, updated_by)
                VALUES (%(tenant_id)s, %(user_id)s, %(persona)s, %(name)s, %(kpi_id)s, %(condition)s, %(threshold)s,
                        %(change_basis)s, %(statuses)s, %(scope_ids)s, %(combine)s, %(window_periods)s, %(cadence)s,
                        %(channels)s, %(origin)s, %(request_text)s, %(message_id)s, %(actor)s, %(actor)s)
                RETURNING rule_id::text""",
                {**rule, "tenant_id": owner["tenant_id"], "user_id": owner["user_id"], "persona": persona,
                 "origin": origin, "request_text": request_text, "message_id": message_id, "actor": actor})).fetchone()
            await self._audit(conn, r["rule_id"], owner["user_id"], "created",
                              {**{k: v for k, v in rule.items()}, "origin": origin, "request": request_text}, actor)
        return r["rule_id"]

    async def update(self, rule_id: str, changes: dict, bump: bool, actor: str | None, action: str = "edited",
                     detail: dict | None = None) -> None:
        """Change a rule (a new version when what it watches changes, so its events dedupe afresh) and audit it."""
        if not changes and not bump:
            return
        sets = [f"{k} = %({k})s" for k in changes] + (["version = version + 1"] if bump else []) + ["updated_by = %(actor)s"]
        async with self.pool.connection() as conn, conn.transaction():
            r = await (await conn.execute(f"UPDATE app.alert_rules SET {', '.join(sets)} WHERE rule_id = %(rid)s "
                                          "RETURNING user_id::text, version",
                                          {**changes, "rid": rule_id, "actor": actor})).fetchone()
            if r:
                await self._audit(conn, rule_id, r["user_id"], action,
                                  detail if detail is not None else {**changes, "version": r["version"]}, actor)

    async def delete(self, rule: dict, actor: str | None) -> None:
        """Delete a rule (its events and deliveries go with it) and keep a 'deleted' audit row."""
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM app.alert_rules WHERE rule_id = %s", (rule["rule_id"],))
            snapshot = {k: rule.get(k) for k in ("name", "kpi_code", "condition", "threshold", "statuses", "scope_ids",
                                                 "combine", "window_periods", "cadence", "channels", "fired_count")}
            await self._audit(conn, rule["rule_id"], rule["user_id"], "deleted", snapshot, actor)

    @staticmethod
    async def _audit(conn, rule_id: str, user_id: str | None, action: str, detail: dict, actor: str | None) -> None:
        await conn.execute("INSERT INTO app.alert_audit (rule_id, user_id, action, detail, actor) VALUES (%s, %s, %s, %s, %s)",
                           (rule_id, user_id, action, Jsonb(_json(detail)), actor))

    async def audit(self, rule_id: str, action: str, detail: dict, actor: str | None) -> None:
        """Add one row to a rule's change log."""
        async with self.pool.connection() as conn:
            r = await (await conn.execute("SELECT user_id::text FROM app.alert_rules WHERE rule_id = %s",
                                          (rule_id,))).fetchone()
            await self._audit(conn, rule_id, r["user_id"] if r else None, action, detail, actor)

    # -- scheduling ----------------------------------------------------------------------------------------------
    async def claim_due(self, limit: int, lease_minutes: int = 10) -> list[str]:
        """Rules due for a check, leased so that another scheduler instance skips them (the check sets the real next
        run). Safe with several schedulers running."""
        async with self.pool.connection() as conn, conn.transaction():
            rows = await (await conn.execute("""
                UPDATE app.alert_rules SET next_run_at = now() + make_interval(mins => %s)
                WHERE rule_id IN (SELECT rule_id FROM app.alert_rules WHERE enabled AND next_run_at <= now()
                                  ORDER BY next_run_at LIMIT %s FOR UPDATE SKIP LOCKED)
                RETURNING rule_id::text""", (lease_minutes, limit))).fetchall()
        return [r["rule_id"] for r in rows]

    async def record_check(self, rule_id: str, *, status: str, result: dict, error: str | None,
                           next_run_at: datetime | None, fired: bool) -> None:
        """Save a check's outcome on the rule (status, result, error, next run) and count a firing."""
        async with self.pool.connection() as conn:
            await conn.execute("""
                UPDATE app.alert_rules SET last_run_at = now(), last_status = %s, last_result = %s, last_error = %s,
                       next_run_at = COALESCE(%s, next_run_at),
                       fired_count = fired_count + %s, last_fired_at = CASE WHEN %s THEN now() ELSE last_fired_at END
                WHERE rule_id = %s""",
                (status, Jsonb(_json(result)), error, next_run_at, 1 if fired else 0, fired, rule_id))

    # -- events --------------------------------------------------------------------------------------------------
    async def insert_event(self, rule: dict, period_key: str, breach_key: str, title: str, message: str,
                           breaches: list[dict], detail: dict) -> str | None:
        """The event id, or None when this rule version already fired for this window and these units."""
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                INSERT INTO app.alert_events (rule_id, user_id, rule_version, period_key, breach_key, title, message,
                                              breaches, detail)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (rule_id, rule_version, period_key, breach_key) DO NOTHING RETURNING event_id::text""",
                (rule["rule_id"], rule["user_id"], rule["version"], period_key, breach_key, title, message,
                 Jsonb(_json(breaches)), Jsonb(_json(detail))))).fetchone()
        return r["event_id"] if r else None

    async def set_diagnosis(self, event_id: str, diagnosis: dict | None) -> None:
        """Attach the driver-tree explanation (why it fired) to an event."""
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE app.alert_events SET diagnosis = %s WHERE event_id = %s",
                               (Jsonb(_json(diagnosis)) if diagnosis else None, event_id))

    async def event(self, event_id: str, user_id: str | None = None) -> dict | None:
        """One event (optionally only if it belongs to `user_id`), with its rule's name and KPI."""
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                SELECT {EVENT_COLS}, r.name AS rule_name, r.persona_code, d.kpi_code, d.kpi_name
                FROM app.alert_events e LEFT JOIN app.alert_rules r USING (rule_id)
                LEFT JOIN app.kpi_definitions d ON d.kpi_id = r.kpi_id
                WHERE e.event_id = %s AND (%s::uuid IS NULL OR e.user_id = %s::uuid)""",
                (event_id, user_id, user_id))).fetchone()
        return dict(r) if r else None

    async def events(self, user_id: str, limit: int = 50, unread: bool = False, rule_id: str | None = None) -> list[dict]:
        """A user's notifications, newest first (optionally unread only or for one rule)."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {EVENT_COLS}, r.name AS rule_name, d.kpi_code, d.kpi_name,
                       COALESCE((SELECT jsonb_agg(jsonb_build_object('channel', dl.channel, 'status', dl.status,
                                                                     'error', dl.error) ORDER BY dl.delivery_id)
                                 FROM app.alert_deliveries dl WHERE dl.event_id = e.event_id), '[]') AS deliveries
                FROM app.alert_events e JOIN app.alert_rules r USING (rule_id)
                JOIN app.kpi_definitions d ON d.kpi_id = r.kpi_id
                WHERE e.user_id = %s AND e.dismissed_at IS NULL AND (NOT %s OR e.read_at IS NULL)
                  AND (%s::uuid IS NULL OR e.rule_id = %s::uuid)
                ORDER BY e.fired_at DESC LIMIT %s""", (user_id, unread, rule_id, rule_id, limit))).fetchall()
        return [dict(r) for r in rows]

    async def unread(self, user_id: str) -> int:
        """How many notifications the user hasn't read or dismissed (the bell's badge)."""
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""SELECT count(*) AS n FROM app.alert_events
                WHERE user_id = %s AND read_at IS NULL AND dismissed_at IS NULL""", (user_id,))).fetchone()
        return int(r["n"])

    async def mark(self, user_id: str, event_ids: list[str] | None, *, read: bool | None = None,
                   dismissed: bool | None = None) -> int:
        """Mark events read / unread / dismissed (every unread one when event_ids is None)."""
        sets = []
        if read is not None:
            sets.append("read_at = " + ("COALESCE(read_at, now())" if read else "NULL"))
        if dismissed:
            sets.append("dismissed_at = now(), read_at = COALESCE(read_at, now())")
        if not sets:
            return 0
        async with self.pool.connection() as conn:
            cur = await conn.execute(f"""UPDATE app.alert_events SET {', '.join(sets)}
                WHERE user_id = %s AND (%s::uuid[] IS NULL OR event_id = ANY(%s::uuid[]))""",
                (user_id, event_ids, event_ids))
        return cur.rowcount

    async def link_conversation(self, event_id: str, user_id: str, conversation_id: str) -> bool:
        """Remember the chat that explains this event (only the user's own active chat)."""
        async with self.pool.connection() as conn:
            cur = await conn.execute("""
                UPDATE app.alert_events e SET conversation_id = c.conversation_id, read_at = COALESCE(e.read_at, now())
                FROM app.conversations c
                WHERE e.event_id = %s AND e.user_id = %s AND c.conversation_id = %s AND c.user_id = e.user_id
                  AND c.status = 'active'""", (event_id, user_id, conversation_id))
        return cur.rowcount > 0

    # -- deliveries ----------------------------------------------------------------------------------------------
    async def add_delivery(self, event_id: str, channel: str, status: str, target: str | None,
                           deliver_after: datetime | None, error: str | None = None) -> int:
        """Queue (or record) one delivery of an event on one channel; returns its id."""
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                INSERT INTO app.alert_deliveries (event_id, channel, status, target, deliver_after, error)
                VALUES (%s, %s, %s, %s, COALESCE(%s, now()), %s) RETURNING delivery_id""",
                (event_id, channel, status, target, deliver_after, error))).fetchone()
        return r["delivery_id"]

    async def claim_deliveries(self, limit: int = 50, event_id: str | None = None) -> list[dict]:
        """Deliveries due now (pending, or held past quiet hours), leased for 5 minutes."""
        async with self.pool.connection() as conn, conn.transaction():
            rows = await (await conn.execute("""
                UPDATE app.alert_deliveries SET deliver_after = now() + interval '5 minutes', attempts = attempts + 1
                WHERE delivery_id IN (SELECT delivery_id FROM app.alert_deliveries
                                      WHERE status IN ('pending', 'held') AND deliver_after <= now()
                                        AND (%s::uuid IS NULL OR event_id = %s::uuid)
                                      ORDER BY deliver_after LIMIT %s FOR UPDATE SKIP LOCKED)
                RETURNING delivery_id, event_id::text, channel, attempts""", (event_id, event_id, limit))).fetchall()
        return [dict(r) for r in rows]

    async def delivered(self, delivery_id: int, target: str) -> None:
        """Mark a delivery as sent."""
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE app.alert_deliveries SET status = 'sent', sent_at = now(), error = NULL, "
                               "target = %s WHERE delivery_id = %s", (target, delivery_id))

    async def delivery_failed(self, delivery_id: int, error: str, retry_minutes: int | None,
                              final_status: str = "failed") -> None:
        """A failed attempt: retried after `retry_minutes`, or given up (`final_status`: failed / skipped)."""
        async with self.pool.connection() as conn:
            if retry_minutes:
                await conn.execute("""UPDATE app.alert_deliveries SET status = 'pending', error = %s,
                    deliver_after = now() + make_interval(mins => %s) WHERE delivery_id = %s""",
                                   (error[:1000], retry_minutes, delivery_id))
            else:
                await conn.execute("UPDATE app.alert_deliveries SET status = %s, error = %s WHERE delivery_id = %s",
                                   (final_status, error[:1000], delivery_id))

    # -- admin ---------------------------------------------------------------------------------------------------
    async def all_rules(self, tenant_id: str) -> list[dict]:
        """Every alert in the tenant, with owner, KPI and counts (the admin Alerts tab)."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT rule_id::text, user_id::text, username, display_name, account_username, persona_code, name,
                       kpi_code, kpi_name, kpi_unit AS unit, kpi_direction AS direction, condition,
                       threshold::float AS threshold, change_basis, statuses, scope_ids, combine, window_periods,
                       cadence, channels, enabled, version, origin, request_text, next_run_at, last_run_at,
                       last_status, last_error, fired_count, last_fired_at, events, failed_deliveries, created_at
                FROM app.v_alert_rules WHERE tenant_id = %s ORDER BY enabled DESC, created_at DESC""",
                (tenant_id,))).fetchall()
        return [dict(r) for r in rows]

    async def rule_history(self, rule_id: str, limit: int = 30) -> dict:
        """One rule's recent events, deliveries and change log (the admin detail view)."""
        async with self.pool.connection() as conn:
            events = await (await conn.execute(f"""
                SELECT {EVENT_COLS},
                       COALESCE((SELECT jsonb_agg(jsonb_build_object('channel', dl.channel, 'status', dl.status,
                                 'target', dl.target, 'attempts', dl.attempts, 'error', dl.error, 'sent_at', dl.sent_at)
                                 ORDER BY dl.delivery_id) FROM app.alert_deliveries dl
                                 WHERE dl.event_id = e.event_id), '[]') AS deliveries
                FROM app.alert_events e WHERE e.rule_id = %s ORDER BY e.fired_at DESC LIMIT %s""",
                (rule_id, limit))).fetchall()
            audit = await (await conn.execute("""
                SELECT a.action, a.detail, a.created_at, u.display_name AS actor
                FROM app.alert_audit a LEFT JOIN app.users u ON u.user_id = a.actor
                WHERE a.rule_id = %s ORDER BY a.created_at DESC, a.audit_id DESC LIMIT %s""",
                (rule_id, limit))).fetchall()
        return {"events": [dict(e) for e in events], "audit": [dict(a) for a in audit]}

    async def delivery_stats(self, tenant_id: str, days: int = 7) -> dict:
        """Deliveries over the last `days` by channel and status (the admin Alerts tab)."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT dl.channel, dl.status, count(*) AS n
                FROM app.alert_deliveries dl JOIN app.alert_events e USING (event_id)
                JOIN app.alert_rules r USING (rule_id)
                WHERE r.tenant_id = %s AND dl.created_at > now() - make_interval(days => %s)
                GROUP BY 1, 2""", (tenant_id, days))).fetchall()
            ev = await (await conn.execute("""
                SELECT count(*) AS n FROM app.alert_events e JOIN app.alert_rules r USING (rule_id)
                WHERE r.tenant_id = %s AND e.fired_at > now() - make_interval(days => %s)""",
                (tenant_id, days))).fetchone()
        out: dict = {"days": days, "events": int(ev["n"]), "deliveries": {}}
        for r in rows:
            out["deliveries"].setdefault(r["channel"], {})[r["status"]] = int(r["n"])
        return out


def _json(v):
    """Values that Jsonb can hold (dates and datetimes as ISO text, Decimals as floats)."""
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: _json(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json(x) for x in v]
    return v
