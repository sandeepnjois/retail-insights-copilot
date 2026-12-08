"""Alerts API. A user manages their own alerts and notifications; admins see and manage everyone's.

  GET    /api/alerts                          this workspace's alerts (the rule in words, last check, next check)
  GET    /api/alerts/options                  what the alert form offers: KPIs, units, cadences, channels set up
  POST   /api/alerts                          create one from the form (the chat creates them with a tool)
  PATCH  /api/alerts/{id}                     edit it (recompiled and checked again), or pause / resume (enabled)
  DELETE /api/alerts/{id}
  POST   /api/alerts/{id}/check               check it now
  GET    /api/alerts/events                   notifications, newest first (?unread=true, ?rule_id=)
  GET    /api/alerts/unread                   {count} for the bell
  POST   /api/alerts/events/read              mark read: {event_ids} or every unread one
  GET    /api/alerts/events/{id}              one notification, with the question that explains it
  POST   /api/alerts/events/{id}/dismiss
  POST   /api/alerts/events/{id}/conversation remember the chat that explains it ({conversation_id})

  GET    /api/admin/alerts                    every alert of the tenant, delivery stats, scheduler and channels
  GET    /api/admin/alerts/{id}               one alert: its events, deliveries and change log
  PATCH  /api/admin/alerts/{id}               pause / resume ({enabled})
  DELETE /api/admin/alerts/{id}
  POST   /api/admin/alerts/{id}/check         check it now (as its owner: under the owner's data access)
  POST   /api/admin/alerts/run                run the scheduler's job now (due checks + due deliveries)
"""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from insights_copilot.admin.router import Admin
from insights_copilot.alerts.engine import OVERALL
from insights_copilot.alerts.notify import webhook_hosts
from insights_copilot.alerts.rules import (
    AlertSpec,
    RuleError,
    Terms,
    describe,
    fmt_value,
)
from insights_copilot.alerts.service import AlertService
from insights_copilot.alerts.worker import HEARTBEAT_KEY
from insights_copilot.config import settings

router = APIRouter(prefix="/api", tags=["alerts"])


def svc(request: Request) -> AlertService:
    """The app's AlertService."""
    return request.app.state.alerts


async def current(request: Request) -> dict:
    """The signed-in user (with a persona chosen), or 401 / 409."""
    user = await request.app.state.current_user(request)
    if not user.get("default_persona"):
        raise HTTPException(409, "Choose a profile first.")
    return {**user, "persona": user["default_persona"]}


User = Annotated[dict, Depends(current)]


class AlertPatch(BaseModel):
    """Changes to an alert from the form or the panel: only the fields given change."""
    model_config = {"extra": "forbid"}
    kpi_code: str | None = Field(None, max_length=12)
    condition: str | None = None
    threshold: float | None = None
    change_basis: str | None = None
    statuses: list[str] | None = None
    scope_ids: list[str] | None = None
    combine: str | None = None
    window_periods: int | None = Field(None, ge=1, le=26)
    cadence: str | None = None
    channels: list[str] | None = None
    name: str | None = Field(None, max_length=160)
    enabled: bool | None = None


class EventIds(BaseModel):
    """Notifications to mark as read (none = all of the user's)."""
    event_ids: list[str] | None = Field(None, max_length=200)
    read: bool = True


class Link(BaseModel):
    """The chat that explains a notification ("Why did this happen?")."""
    conversation_id: str


async def _own(request: Request, user: dict, rule_id: str) -> dict:
    rule = await svc(request).repo.rule(rule_id, user["user_id"])
    if not rule:
        raise HTTPException(404, "Alert not found.")
    return rule


def explain_question(event: dict, terms: Terms) -> str:
    """The question that opens the chat explaining an alert: a why-question about the KPI, the unit and the window it
    fired for, which the copilot sends to the Diagnostic Analyst (the driver tree)."""
    d = event.get("detail") or {}
    kpi = d.get("kpi") or {}
    name = kpi.get("kpi_name") or event.get("kpi_name") or "the KPI"
    period = (d.get("period") or {}).get("text") or ""
    breaches = event.get("breaches") or []
    focus = (event.get("diagnosis") or {}).get("for")
    b = next((x for x in breaches if x.get("scope_id") == focus), breaches[0] if breaches else {})
    where = (f"across my {terms.units}" if b.get("scope_id") == OVERALL
             else f"at {b.get('scope_id')}" + (f" {b['name']}" if b.get("name") and b["name"] != b.get("scope_id") else ""))
    value = fmt_value(kpi.get("unit") or "", b.get("value"), terms)
    if d.get("condition") in ("rises", "falls") and b.get("previous") is not None:
        verb = "rise" if d["condition"] == "rises" else "fall"
        return (f"Why did {name} {verb} {where} in {period}, from {fmt_value(kpi.get('unit') or '', b['previous'], terms)} "
                f"to {value}?")
    if d.get("condition") == "status":
        return f"Why is {name} {b.get('status') or ''} {where} in {period} ({value})?".replace("  ", " ")
    return f"Why was {name} {value} {where} in {period}?"


# -- user -----------------------------------------------------------------------------------------------------------
@router.get("/alerts")
async def list_alerts(request: Request, user: User) -> dict:
    """The user's alerts."""
    return {"alerts": await svc(request).list(user["user_id"]), "unread": await svc(request).repo.unread(user["user_id"])}


@router.get("/alerts/options")
async def alert_options(request: Request, user: User) -> dict:
    """What the alert form offers: the user's KPIs, units, conditions, cadences and channels set up."""
    return await svc(request).options(user)


@router.post("/alerts", status_code=201)
async def create_alert(request: Request, user: User, body: AlertSpec) -> dict:
    """Create an alert from the form (the same rule the chat tool compiles)."""
    try:
        return await svc(request).create(user, body, origin="form", actor=user["user_id"])
    except RuleError as e:
        raise HTTPException(422, str(e)) from e


@router.patch("/alerts/{rule_id}")
async def edit_alert(request: Request, user: User, rule_id: str, body: AlertPatch) -> dict:
    """Change, pause or resume one of the user's alerts."""
    rule = await _own(request, user, rule_id)
    patch = body.model_dump(exclude_unset=True)
    try:
        out = None
        if "enabled" in patch:
            out = await svc(request).set_enabled(rule, bool(patch.pop("enabled")), user["user_id"])
            rule = await svc(request).repo.rule(rule_id)
        if patch:
            out = await svc(request).update(rule, patch, user["user_id"])
    except RuleError as e:
        raise HTTPException(422, str(e)) from e
    except ValueError as e:                     # an invalid field value (AlertSpec validation)
        raise HTTPException(422, str(e)) from e
    return out or await svc(request).view(rule)


@router.delete("/alerts/{rule_id}", status_code=204)
async def delete_alert(request: Request, user: User, rule_id: str) -> None:
    """Delete one of the user's alerts."""
    await svc(request).delete(await _own(request, user, rule_id), user["user_id"])


@router.post("/alerts/{rule_id}/check")
async def check_alert(request: Request, user: User, rule_id: str) -> dict:
    """Check one of the user's alerts now (it may fire)."""
    rule = await _own(request, user, rule_id)
    result = await svc(request).check(rule["rule_id"], reason="manual", actor=user["user_id"])
    return {**await svc(request).view(await svc(request).repo.rule(rule_id)), "check": result}


@router.get("/alerts/unread")
async def unread(request: Request, user: User) -> dict:
    """The number of unread notifications."""
    return {"count": await svc(request).repo.unread(user["user_id"])}


@router.get("/alerts/events")
async def events(request: Request, user: User, unread: bool = False, rule_id: str | None = None,
                 limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    """The user's notifications."""
    return await svc(request).repo.events(user["user_id"], limit, unread, rule_id)


@router.post("/alerts/events/read")
async def mark_read(request: Request, user: User, body: EventIds) -> dict:
    """Mark notifications as read."""
    n = await svc(request).repo.mark(user["user_id"], body.event_ids, read=body.read)
    return {"updated": n, "unread": await svc(request).repo.unread(user["user_id"])}


@router.get("/alerts/events/{event_id}")
async def event(request: Request, user: User, event_id: str) -> dict:
    """One notification, with the why-question to ask."""
    ev = await svc(request).repo.event(event_id, user["user_id"])
    if not ev:
        raise HTTPException(404, "Notification not found.")
    return {**ev, "question": explain_question(ev, svc(request).terms)}


@router.post("/alerts/events/{event_id}/dismiss", status_code=204)
async def dismiss(request: Request, user: User, event_id: str) -> None:
    """Dismiss a notification."""
    if not await svc(request).repo.mark(user["user_id"], [event_id], dismissed=True):
        raise HTTPException(404, "Notification not found.")


@router.post("/alerts/events/{event_id}/conversation", status_code=204)
async def link_conversation(request: Request, user: User, event_id: str, body: Link) -> None:
    """Link the chat that explains a notification to it."""
    if not await svc(request).repo.link_conversation(event_id, user["user_id"], body.conversation_id):
        raise HTTPException(404, "Notification or chat not found.")


# -- admin ----------------------------------------------------------------------------------------------------------
async def _heartbeat(request: Request) -> dict | None:
    try:
        raw = await request.app.state.redis.get(HEARTBEAT_KEY)
    except Exception:  # noqa: BLE001
        return None
    return json.loads(raw) if raw else None


@router.get("/admin/alerts")
async def admin_alerts(request: Request, admin: Admin) -> dict:
    """Admin: every alert, delivery stats, the scheduler's heartbeat and the channels set up."""
    s, service = settings(), svc(request)
    rules = await service.repo.all_rules(admin["tenant_id"])
    for r in rules:
        r["description"] = describe(r, {k: r.get(k) for k in ("kpi_code", "kpi_name", "unit", "direction")},
                                    service.terms)
    return {"alerts": rules, "stats": await service.repo.delivery_stats(admin["tenant_id"]),
            "scheduler": {"enabled": s.alerts_enabled, "heartbeat": await _heartbeat(request),
                          "tick_seconds": s.alerts_tick_seconds, "run_hour": s.alerts_run_hour},
            "channels": {"email": {"available": s.email_enabled, "from": s.smtp_from or None,
                                   "host": s.smtp_host or None},
                         "chat": {"available": bool(webhook_hosts()), "hosts": webhook_hosts()}}}


async def _any(request: Request, rule_id: str, tenant_id: str) -> dict:
    rule = await svc(request).repo.rule(rule_id)
    if not rule or rule["tenant_id"] != str(tenant_id):
        raise HTTPException(404, "Alert not found.")
    return rule


@router.get("/admin/alerts/{rule_id}")
async def admin_alert(request: Request, admin: Admin, rule_id: str) -> dict:
    """Admin: one alert with its events, deliveries and change log."""
    rule = await _any(request, rule_id, admin["tenant_id"])
    owner = await svc(request).repo.owner(rule["user_id"])
    return {**await svc(request).view(rule, owner), "owner": {k: owner.get(k) for k in ("username", "display_name",
                                                                                       "timezone")},
            **await svc(request).repo.rule_history(rule_id)}


class Enabled(BaseModel):
    """Pause (false) or resume (true) an alert."""
    enabled: bool


@router.patch("/admin/alerts/{rule_id}")
async def admin_toggle(request: Request, admin: Admin, rule_id: str, body: Enabled) -> dict:
    """Admin: pause or resume anyone's alert."""
    return await svc(request).set_enabled(await _any(request, rule_id, admin["tenant_id"]), body.enabled,
                                          admin["user_id"])


@router.delete("/admin/alerts/{rule_id}", status_code=204)
async def admin_delete(request: Request, admin: Admin, rule_id: str) -> None:
    """Admin: delete anyone's alert."""
    await svc(request).delete(await _any(request, rule_id, admin["tenant_id"]), admin["user_id"])


@router.post("/admin/alerts/{rule_id}/check")
async def admin_check(request: Request, admin: Admin, rule_id: str) -> dict:
    """Admin: check an alert now, as its owner."""
    rule = await _any(request, rule_id, admin["tenant_id"])
    return await svc(request).check(rule["rule_id"], reason="admin", actor=admin["user_id"])


@router.post("/admin/alerts/run")
async def admin_run(request: Request, admin: Admin) -> dict:
    """Admin: run the due checks and deliveries now."""
    return await svc(request).run_due()
