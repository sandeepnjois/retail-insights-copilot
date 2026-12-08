"""Alerts: create (from chat or the form), check, explain and deliver.

    create ─► compile_rule (governed KPI, owner's units) ─► app.alert_rules ─► first check right away
    check  ─► owner's scope now (resolve_scope: access changes apply; never widened)
           ─► the window: latest complete period(s) of the pack's time grain
           ─► run_kpi under the owner's RLS (and the window before, for rises / falls) ─► evaluate
           ─► met: an event (deduplicated per rule version + window + breaching units)
                   + the driver-tree walk for the KPI over the window (why it fired; no LLM)
                   + a delivery per channel (email / chat webhook; held during the person's quiet hours)
           ─► next check by cadence, in the owner's timezone
    deliver ─► pending / held-and-due deliveries, retried 3 times (1, 5, 30 min)

Used by the API (chat tools, /api/alerts, admin) and by the scheduler process (alerts/worker.py). Nothing here names a
use case: KPIs come from the governed catalog, units and periods from the pack's binding.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime

from psycopg_pool import AsyncConnectionPool

from insights_copilot import observability as obs
from insights_copilot.alerts.engine import (
    OVERALL,
    breach_key,
    evaluate,
    severity,
    summary,
)
from insights_copilot.alerts.notify import (
    NOTIFIERS,
    DeliveryError,
    Notification,
    Notifier,
    target_label,
)
from insights_copilot.alerts.repository import AlertRepository
from insights_copilot.alerts.rules import (
    CADENCE_WORDS,
    RULE_FIELDS,
    SEMANTIC_FIELDS,
    AlertEdit,
    AlertSpec,
    RuleError,
    Terms,
    compile_rule,
    condition_text,
    describe,
    latest_period,
    next_run,
    pack_terms,
    period_key,
    period_text,
    quiet_until,
    windows,
    zone,
)
from insights_copilot.alerts.sources import KpiSource, McpSources
from insights_copilot.config import settings
from insights_copilot.security.scope import resolve_scope, scope_items
from insights_copilot.usecase import usecase

log = logging.getLogger("alerts")
RETRY_MINUTES = (1, 5, 30)            # after the 1st, 2nd, 3rd failed attempt; then the delivery is given up
DIAGNOSE_SECONDS = 90


class AlertService:
    """Alerts end to end: create and edit rules, check them under the owner's access, record events, deliver."""
    def __init__(self, pool: AsyncConnectionPool, sources: KpiSource | None = None,
                 notifiers: dict[str, Notifier] | None = None, terms: Terms | None = None,
                 clock: Callable[[], datetime] | None = None):
        self.pool = pool
        self.repo = AlertRepository(pool)
        self.sources = sources or McpSources()
        self.notifiers = notifiers if notifiers is not None else NOTIFIERS
        self.terms = terms or pack_terms()
        self.clock = clock or (lambda: datetime.now(UTC))
        self._background: set[asyncio.Task] = set()

    # -- reading ---------------------------------------------------------------------------------------------------
    async def _names(self, owner: dict, ids: list[str] | None) -> dict[str, str]:
        async with self.pool.connection() as conn:
            items = await scope_items(conn, ids, owner.get("data_schema") or "tenant")
        return {i["id"]: i["name"] or i["id"] for i in items}

    async def view(self, rule: dict, owner: dict | None = None, names: dict[str, str] | None = None) -> dict:
        """A rule as the app shows it: its fields, the KPI, the units by name and the rule in one sentence."""
        if names is None:
            owner = owner or await self.repo.owner(rule["user_id"])
            names = await self._names(owner, list(rule["scope_ids"])) if rule["scope_ids"] else {}
        kpi = {k: rule.get(k) for k in ("kpi_code", "kpi_name", "unit", "direction")}
        return {**{k: rule.get(k) for k in ("rule_id", "name", "condition", "threshold", "change_basis", "statuses",
                                            "scope_ids", "combine", "window_periods", "cadence", "channels", "enabled",
                                            "version", "origin", "request_text", "next_run_at", "last_run_at",
                                            "last_status", "last_result", "last_error", "fired_count", "last_fired_at",
                                            "created_at", "persona_code")},
                "kpi": kpi, "scope": [{"id": i, "name": names.get(i, i)} for i in rule["scope_ids"]],
                "description": describe(rule, kpi, self.terms, names)}

    async def list(self, user_id: str) -> list[dict]:
        """A workspace's alerts as cards."""
        rules = await self.repo.rules(user_id)
        if not rules:
            return []
        owner = await self.repo.owner(user_id)
        names = await self._names(owner, sorted({i for r in rules for i in r["scope_ids"]}) or None)
        return [await self.view(r, owner, names) for r in rules]

    async def default_channels(self, owner: dict) -> list[str]:
        """New alerts are delivered in the app, plus by email when the person gets alert emails and email is set up,
        plus their chat channel when they have one."""
        out = ["in_app"]
        if owner.get("alert_email") and self.notifiers.get("email") and self.notifiers["email"].available():
            out.append("email")
        if owner.get("alert_chat_webhook"):
            out.append("chat")
        return out

    def channel_reasons(self, owner: dict) -> dict[str, str]:
        """Why each outside channel can't be used for this person ("" = it can): not set up on the deployment (the
        person can't fix that) or not set up in their Settings > Notifications (they can)."""
        email_ok = bool(self.notifiers.get("email") and self.notifiers["email"].available())
        return {"email": "Email isn't set up on this deployment (an administrator has to add it)." if not email_ok
                else "" if owner.get("alert_email") else "Alert emails are off in Settings > Notifications.",
                "chat": "" if owner.get("alert_chat_webhook")
                else "Add your chat channel's webhook in Settings > Notifications."}

    async def options(self, user: dict) -> dict:
        """What the alert form offers this user: their KPIs, units, cadences and the channels set up for them."""
        owner = await self.repo.owner(user["user_id"]) or {}
        reasons = self.channel_reasons(owner)
        return {"kpis": await self.repo.kpis(user["user_id"], user["persona"]),
                "scope_items": [{"id": s["id"], "name": s.get("name") or s["id"]} for s in user.get("scope") or []],
                "cadences": [{"value": k, "label": v} for k, v in CADENCE_WORDS.items()],
                "channels": {"in_app": {"available": True},
                             "email": {"available": not reasons["email"], "reason": reasons["email"]},
                             "chat": {"available": not reasons["chat"], "reason": reasons["chat"]}},
                "default_channels": await self.default_channels(owner) if owner else ["in_app"],
                "words": {"unit": self.terms.unit, "units": self.terms.units, "group": self.terms.group,
                          "period": self.terms.period, "periods": self.terms.periods},
                "max_alerts": settings().alerts_per_user}

    # -- writing ---------------------------------------------------------------------------------------------------
    async def _compile(self, owner: dict, user: dict, spec: AlertSpec) -> tuple[dict, dict, dict[str, str]]:
        """(rule fields, the KPI, names of the owner's units) - against the owner's access now."""
        kpi = await self.repo.kpi(owner["tenant_id"], spec.kpi_code)
        scope = await resolve_scope(self.pool, user["user_id"], user["persona"], ttl=0)
        names = await self._names(owner, list(scope.scope_ids))
        rule = compile_rule(spec, kpi, list(scope.scope_ids), self.terms, await self.default_channels(owner), names)
        return rule, kpi, names

    async def create(self, user: dict, spec: AlertSpec, *, origin: str = "form", request_text: str | None = None,
                     message_id: str | None = None, actor: str | None = None, check: bool = True) -> dict:
        """Compile and save a rule for `user` ({user_id, persona}), then check it once. RuleError if it can't be."""
        owner = await self.repo.owner(user["user_id"])
        if not owner:
            raise RuleError("Unknown user.")
        if await self.repo.count(user["user_id"]) >= settings().alerts_per_user:
            raise RuleError(f"You already have {settings().alerts_per_user} alerts. Delete one you no longer need first.")
        rule, _, _ = await self._compile(owner, user, spec)
        dropped = await self._settle_channels(owner, rule)
        rule_id = await self.repo.insert(owner, user["persona"], rule, origin=origin, request_text=request_text,
                                         message_id=message_id, actor=actor or user["user_id"])
        result = await self.check(rule_id, reason="created") if check else None
        reasons = self.channel_reasons(owner)
        return {**await self.view(await self.repo.rule(rule_id), owner), "check": result,
                "channels_not_set_up": {c: reasons.get(c) or "It isn't set up." for c in dropped}}

    async def _settle_channels(self, owner: dict, rule: dict) -> list[str]:
        """Drop channels this person hasn't set up (no chat webhook, alert emails off or no email on the deployment),
        so the rule says how it will really be delivered. Returns what was dropped, to tell them."""
        ok = set(await self.default_channels(owner))
        dropped = [c for c in rule["channels"] if c not in ok]
        rule["channels"] = [c for c in rule["channels"] if c in ok] or ["in_app"]
        return dropped

    async def update(self, rule: dict, patch: dict, actor: str) -> dict:
        """Edit a rule: the fields sent change; the rule is compiled again (same checks as creating one). A change to
        what it watches makes a new version (which may fire again for the same window); it is checked at once."""
        owner = await self.repo.owner(rule["user_id"])
        kpi = {k: rule.get(k) for k in ("kpi_code", "kpi_name", "unit", "direction")}
        names = await self._names(owner, list(rule["scope_ids"]) or None)
        # a name the copilot made up from the rule follows the rule; a name the person gave stays
        auto_name = condition_text(rule, kpi, self.terms, names, with_kpi=True)[:160] == rule["name"]
        spec = AlertSpec.model_validate({"kpi_code": rule["kpi_code"], "condition": rule["condition"],
                                         "threshold": rule["threshold"], "change_basis": rule["change_basis"],
                                         "statuses": rule["statuses"], "scope_ids": rule["scope_ids"],
                                         "combine": rule["combine"], "window_periods": rule["window_periods"],
                                         "cadence": rule["cadence"], "channels": rule["channels"],
                                         "name": "" if auto_name else rule["name"],
                                         **{k: v for k, v in patch.items() if k in AlertSpec.model_fields}})
        compiled, _, _ = await self._compile(owner, {"user_id": rule["user_id"], "persona": rule["persona_code"]}, spec)
        if "channels" in patch:
            await self._settle_channels(owner, compiled)
        changes = {k: compiled[k] for k in RULE_FIELDS if _differs(compiled[k], rule.get(k))}
        bump = any(k in changes for k in SEMANTIC_FIELDS)
        if "cadence" in changes:
            changes["next_run_at"] = next_run(compiled["cadence"], owner["timezone"], self.clock(),
                                              settings().alerts_run_hour, settings().alerts_weekly_day)
        await self.repo.update(rule["rule_id"], changes, bump, actor)
        if bump and rule["enabled"]:
            await self.check(rule["rule_id"], reason="edited")
        return await self.view(await self.repo.rule(rule["rule_id"]), owner)

    async def set_enabled(self, rule: dict, enabled: bool, actor: str) -> dict:
        """Pause or resume an alert (resuming schedules its next check)."""
        if enabled != rule["enabled"]:
            changes: dict = {"enabled": enabled}
            if enabled:                 # resumed: the next scheduled time from now (not a backlog of missed checks)
                owner = await self.repo.owner(rule["user_id"])
                changes["next_run_at"] = next_run(rule["cadence"], owner["timezone"], self.clock(),
                                                  settings().alerts_run_hour, settings().alerts_weekly_day)
            await self.repo.update(rule["rule_id"], changes, False, actor, "resumed" if enabled else "paused",
                                   {"enabled": enabled})
        return await self.view(await self.repo.rule(rule["rule_id"]))

    async def delete(self, rule: dict, actor: str) -> None:
        """Delete an alert."""
        await self.repo.delete(rule, actor)

    # -- checking --------------------------------------------------------------------------------------------------
    async def check(self, rule_id: str, *, reason: str = "schedule", actor: str | None = None) -> dict:
        """Check one rule now. Returns what it saw: {status, period, values, breaches, event_id, already_notified,
        message}. Never raises for data problems: they are recorded on the rule (last_status = error)."""
        rule = await self.repo.rule(rule_id)
        if not rule:
            raise LookupError("alert not found")
        owner = await self.repo.owner(rule["user_id"])
        now = self.clock()
        s = settings()
        nxt = next_run(rule["cadence"], owner["timezone"], now, s.alerts_run_hour, s.alerts_weekly_day)
        with obs.span("alert_check", "CHAIN", inputs={"rule_id": rule_id, "reason": reason},
                      attributes={"alert.kpi": rule["kpi_code"], "alert.user": owner["username"],
                                  "alert.condition": rule["condition"]}) as sp:
            result = await self._check(rule, owner, now, nxt)
            sp.set_outputs(result)
        if actor:
            await self.repo.audit(rule_id, "checked", {"status": result["status"], "event_id": result.get("event_id")},
                                  actor)
        return result

    async def _check(self, rule: dict, owner: dict, now: datetime, nxt: datetime) -> dict:
        async def fail(msg: str, status: str = "error") -> dict:
            await self.repo.record_check(rule["rule_id"], status=status, result={"checked_at": now, "message": msg},
                                         error=msg if status == "error" else None, next_run_at=nxt, fired=False)
            return {"status": status, "message": msg, "values": [], "breaches": [], "event_id": None}

        try:
            scope = await resolve_scope(self.pool, rule["user_id"], rule["persona_code"], ttl=0)
        except PermissionError:
            return await fail("The owner no longer has this role, so the alert can't be checked.")
        allowed = list(scope.scope_ids)
        units = [i for i in rule["scope_ids"] if i in allowed] if rule["scope_ids"] else allowed
        if not units:
            return await fail(f"The owner no longer has access to the {self.terms.units} this alert watches.")
        p = usecase().period
        latest = latest_period(p, now.astimezone(zone(owner["timezone"])).date())
        (lo, hi), prev = windows(p, rule["window_periods"], latest)
        narrowed = units if set(units) != set(allowed) else None
        try:
            cur = await self.sources.run_kpi(rule["user_id"], rule["persona_code"], rule["kpi_code"],
                                             p.start_of(lo), p.end_of(hi), narrowed)
            before = None
            if rule["condition"] in ("rises", "falls"):
                if not prev:
                    return await fail(f"There is no earlier {self.terms.period} of data to compare with yet.", "no_data")
                before = await self.sources.run_kpi(rule["user_id"], rule["persona_code"], rule["kpi_code"],
                                                    p.start_of(prev[0]), p.end_of(prev[1]), narrowed)
        except Exception as e:  # noqa: BLE001 - recorded on the rule, shown to the owner and the admin
            log.warning("alert %s: KPI unavailable: %s", rule["rule_id"], e)
            return await fail(f"The KPI couldn't be computed: {str(e)[:300]}")
        names = await self._names(owner, units)
        chk = evaluate(rule, cur, before, units, names, usecase().scope.id, rule.get("evaluate_on") or "value")
        kpi = {k: rule.get(k) for k in ("kpi_code", "kpi_name", "unit", "direction")}
        ptext = period_text(lo, hi, self.terms)
        status = "no_data" if chk.no_data else "firing" if chk.breaches else "ok"
        event_id, already = None, False
        if chk.breaches:
            title, message, lines = summary(rule, kpi, chk, lo, hi, self.terms, names)
            breaches = [{**b.to_dict(), "text": t} for b, t in zip(chk.breaches, lines, strict=True)]
            detail = {"kpi": kpi, "condition": rule["condition"], "threshold": rule["threshold"],
                      "statuses": rule["statuses"], "change_basis": rule["change_basis"], "combine": rule["combine"],
                      "period": {"first": lo, "last": hi, "text": ptext, "start": p.start_of(lo), "end": p.end_of(hi)},
                      "previous_period": {"first": prev[0], "last": prev[1]} if prev else None, "units": units}
            event_id = await self.repo.insert_event(rule, period_key(lo, hi), breach_key(chk.breaches), title, message,
                                                    breaches, detail)
            already = event_id is None
            if event_id:
                if settings().alerts_diagnose:
                    await self.repo.set_diagnosis(event_id, await self._diagnose(rule, chk, lo, hi, narrowed))
                await self._queue(rule, owner, event_id, now)
            message_out = message if event_id else f"{message} (already notified for {ptext})"
        elif chk.no_data:
            message_out = f"No data for {ptext} yet."
        else:
            message_out = f"Not met in {ptext}."
        result = {"status": status, "message": message_out, "period": {"first": lo, "last": hi, "text": ptext},
                  "values": chk.values, "breaches": [b.to_dict() for b in chk.breaches], "event_id": event_id,
                  "already_notified": already, "checked_at": now}
        await self.repo.record_check(rule["rule_id"], status=status, result=result, error=None, next_run_at=nxt,
                                     fired=bool(event_id))
        return result

    async def _diagnose(self, rule: dict, chk, lo: int, hi: int, narrowed: list[str] | None) -> dict | None:
        """Why it fired: the governed driver-tree walk over the window, for the worst breach (or the units together
        when the rule is on the rollup)."""
        worst = max(chk.breaches, key=lambda b: severity(rule, b, rule.get("direction") or ""))
        ids = narrowed if worst.scope_id == OVERALL else [worst.scope_id]
        try:
            d = await asyncio.wait_for(self.sources.explain(rule["user_id"], rule["persona_code"], rule["kpi_code"],
                                                            lo, hi, ids), timeout=DIAGNOSE_SECONDS)
        except Exception as e:  # noqa: BLE001 - an alert without its explanation still goes out
            log.warning("alert %s: diagnosis failed: %s", rule["rule_id"], e)
            return None
        return {**d, "for": worst.scope_id} if d else None

    async def _queue(self, rule: dict, owner: dict, event_id: str, now: datetime) -> None:
        """One delivery per channel outside the app; delivered right away unless quiet hours hold it."""
        held = quiet_until(now, owner["timezone"], owner.get("quiet_hours_start"), owner.get("quiet_hours_end"))
        queued = False
        for ch in rule["channels"]:
            if ch == "in_app":
                continue
            n = self.notifiers.get(ch)
            skip = ("not available on this deployment" if not n or not n.available()
                    else "alert emails are turned off in Settings" if ch == "email" and not owner.get("alert_email")
                    else "no email address" if ch == "email" and not owner.get("email")
                    else "no chat channel in Settings" if ch == "chat" and not owner.get("alert_chat_webhook") else "")
            if skip:
                await self.repo.add_delivery(event_id, ch, "skipped", None, None, skip)
                continue
            await self.repo.add_delivery(event_id, ch, "held" if held else "pending", None, held)
            queued = queued or not held
        if queued:                      # deliver now, without holding up the caller (a chat turn, a check)
            task = asyncio.create_task(self.deliver_due(event_id=event_id))
            self._background.add(task)
            task.add_done_callback(self._background.discard)

    async def run_due(self, limit: int = 50) -> dict:
        """The scheduler's job: check every rule that is due, then send the deliveries that are due."""
        ids = await self.repo.claim_due(limit)
        counts = {"checked": 0, "fired": 0, "errors": 0}
        for rid in ids:
            try:
                r = await self.check(rid)
                counts["checked"] += 1
                counts["fired"] += 1 if r.get("event_id") else 0
                counts["errors"] += 1 if r.get("status") == "error" else 0
            except Exception:
                log.exception("alert %s: check failed", rid)
                counts["errors"] += 1
        counts.update(await self.deliver_due())
        return counts

    # -- delivering ------------------------------------------------------------------------------------------------
    def notification(self, event: dict, rule: dict | None) -> Notification:
        """The message for an event, on every channel."""
        diag = event.get("diagnosis") or {}
        kpi = {k: (rule or {}).get(k) for k in ("kpi_code", "kpi_name", "unit", "direction")}
        return Notification(
            title=event["title"], message=event["message"], lines=[b.get("text", "") for b in event.get("breaches") or []],
            why=diag.get("headline") or "", link=f"{settings().app_url.rstrip('/')}/#/alerts/{event['event_id']}",
            rule=describe(rule, kpi, self.terms) if rule else "",
            app_name=str((usecase().ui or {}).get("app_name") or "Insights Copilot"))

    async def deliver_due(self, limit: int = 50, event_id: str | None = None) -> dict:
        """Send deliveries that are due (after quiet hours, retries); returns counts by outcome."""
        sent = failed = 0
        for d in await self.repo.claim_deliveries(limit, event_id):
            ev = await self.repo.event(d["event_id"])
            rule = await self.repo.rule(ev["rule_id"]) if ev else None
            owner = await self.repo.owner(ev["user_id"]) if ev else None
            n = self.notifiers.get(d["channel"])
            target = (owner or {}).get("email" if d["channel"] == "email" else "alert_chat_webhook")
            if not ev or not n or not target:
                await self.repo.delivery_failed(d["delivery_id"], "nothing to deliver to any more", None, "skipped")
                continue
            try:
                await n.send(target, self.notification(ev, rule))
                await self.repo.delivered(d["delivery_id"], target_label(d["channel"], target))
                sent += 1
            except DeliveryError as e:
                retry = RETRY_MINUTES[d["attempts"] - 1] if d["attempts"] <= len(RETRY_MINUTES) else None
                await self.repo.delivery_failed(d["delivery_id"], str(e), retry)
                failed += 0 if retry else 1
                log.warning("alert delivery %s (%s) failed: %s", d["delivery_id"], d["channel"], e)
        return {"sent": sent, "failed": failed}

    async def send_test(self, user_id: str, channel: str) -> str:
        """Settings > Notifications: send a test message on a channel; returns where it went."""
        owner = await self.repo.owner(user_id)
        n = self.notifiers.get(channel)
        target = (owner or {}).get("email" if channel == "email" else "alert_chat_webhook")
        if not n or not n.available():
            raise DeliveryError(f"{channel} isn't set up on this deployment.")
        if not target:
            raise DeliveryError("Add your chat channel's webhook first." if channel == "chat" else "No email address.")
        app = str((usecase().ui or {}).get("app_name") or "Insights Copilot")
        await n.send(target, Notification(title="Test notification",
                                          message=f"Alerts from {app} will arrive here.",
                                          link=f"{settings().app_url.rstrip('/')}/#/alerts", app_name=app))
        return target_label(channel, target)

    # -- chat ------------------------------------------------------------------------------------------------------
    async def chat_vars(self, user_id: str, persona: str) -> dict[str, str]:
        """{{alert_kpis}} and {{alert_list}} for the orchestrator's alerts section."""
        kpis = await self.repo.kpis(user_id, persona)
        dirs = {"higher_is_better": "higher is better", "lower_is_better": "lower is better"}
        mine = [k for k in kpis if k["mine"]]
        rest = [k for k in kpis if not k["mine"]]
        lines = [f"  - {k['kpi_code']} {k['kpi_name']} ({k['unit']}; {dirs.get(k['direction'], k['direction'])})"
                 for k in mine]
        if rest:
            lines.append("  - also available: " + "; ".join(f"{k['kpi_code']} {k['kpi_name']} ({k['unit']})"
                                                           for k in rest[:40]))
        rules = await self.list(user_id)
        listed = [f"  - [{r['rule_id'][:8]}] {r['name']} ({'on' if r['enabled'] else 'paused'}): {r['description']}"
                  for r in rules[:20]]
        return {"alert_kpis": "\n".join(lines) or "  (none)", "alert_list": "\n".join(listed) or "  (none yet)"}

    def card(self, view: dict, action: str) -> dict:
        """The alert card under a chat answer (content block type 'alert')."""
        chk = view.get("check") or view.get("last_result") or {}
        return {"type": "alert", "action": action, **{k: view.get(k) for k in (
            "rule_id", "name", "description", "kpi", "scope", "condition", "threshold", "statuses", "cadence",
            "channels", "enabled", "window_periods")},
            "check": {k: chk.get(k) for k in ("status", "message", "period", "values", "event_id", "already_notified")}
            if chk else None}

    async def chat_set(self, user: dict, spec: AlertSpec, request_text: str, message_id: str | None) -> tuple[dict | None, str]:
        """The `set_alert` chat tool: compile and save the rule, check it once; returns (card, text for the model)."""
        try:
            v = await self.create(user, spec, origin="chat", request_text=request_text, message_id=message_id)
        except RuleError as e:
            return None, f"The alert was NOT created: {e} Tell the user and ask for what is missing."
        chk = v.get("check") or {}
        fired = (" It fired on this first check and the user has been notified"
                 + ("" if v["channels"] == ["in_app"] else f" ({', '.join(c for c in v['channels'] if c != 'in_app')} too)")
                 + ".") if chk.get("event_id") else ""
        words = {"email": "email", "chat": "their team chat channel"}
        missing = "".join(f" NOT delivered by {words.get(c, c)}: {why} Tell the user plainly, in these terms."
                          for c, why in v["channels_not_set_up"].items())
        return self.card(v, "created"), (
            f"Alert created (id {v['rule_id'][:8]}): {v['description']} First check ({(chk.get('period') or {}).get('text', '')}): "
            f"{chk.get('message', 'not run')}.{fired}{missing} The user sees the alert as a card under your answer, with its "
            "first check; confirm it in one or two sentences and don't repeat every detail.")

    async def _by_ref(self, user: dict, alert_id: str) -> dict | None:
        """One of the user's alerts by its id or the id's first characters (as listed to the model)."""
        ref = (alert_id or "").strip().lower().strip("[]")
        rules = [r for r in await self.repo.rules(user["user_id"]) if ref and r["rule_id"].startswith(ref)]
        return rules[0] if len(rules) == 1 else None

    async def chat_edit(self, user: dict, edit: AlertEdit) -> tuple[dict | None, str]:
        """The `edit_alert` chat tool: change only what the user asked; returns (card, text for the model)."""
        rule = await self._by_ref(user, edit.alert_id)
        if not rule:
            return None, "No alert of this user has that id. Use an id from the list of their alerts."
        patch = edit.patch(rule["channels"])
        if not patch:
            return None, "Nothing to change was given. Ask the user what to change."
        owner = await self.repo.owner(rule["user_id"])
        wanted = list(patch.get("channels") or [])
        try:
            v = await self.update(rule, patch, user["user_id"])
        except RuleError as e:
            return None, f"The alert was NOT changed: {e} Tell the user and ask for what is missing."
        ok = set(await self.default_channels(owner))
        missing = [c for c in wanted if c not in ok and c != "in_app"]
        now = ", ".join(c.replace("in_app", "in the app").replace("chat", "team chat channel") for c in v["channels"])
        note = (" NOT added: " + " and ".join("email (alert emails are off or email isn't set up)" if c == "email"
                else "their team chat channel (they have no webhook in Settings > Notifications)" for c in missing)
                + f". The alert is delivered only {now}. Tell the user plainly; they can add it in Settings > "
                "Notifications and then ask again.") if missing else ""
        return self.card(v, "edited"), (f"Alert changed (id {v['rule_id'][:8]}): {v['description']} "
                                        f"Last check: {(v.get('last_result') or {}).get('message', 'not run')}.{note} "
                                        "Confirm the change in one sentence.")

    async def chat_change(self, user: dict, alert_id: str, action: str) -> tuple[dict | None, str]:
        """The `change_alert` chat tool: pause, resume or delete; returns (card, text for the model)."""
        rule = await self._by_ref(user, alert_id)
        if not rule:
            return None, "No alert of this user has that id. Use an id from the list of their alerts."
        if action == "delete":
            await self.delete(rule, user["user_id"])
            v = await self.view(rule)
            return self.card({**v, "enabled": False}, "deleted"), f"Deleted the alert '{rule['name']}'."
        v = await self.set_enabled(rule, action == "resume", user["user_id"])
        return self.card(v, "resumed" if action == "resume" else "paused"), \
            f"The alert '{rule['name']}' is {'on again' if action == 'resume' else 'paused'}."


def _differs(a, b) -> bool:
    """Has a rule field changed? (lists by value, numbers within rounding)"""
    if isinstance(a, (list, tuple)) or isinstance(b, (list, tuple)):
        return list(a or []) != list(b or [])
    if a is None or b is None:
        return a is not b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(float(a) - float(b)) > 1e-9
    return a != b
