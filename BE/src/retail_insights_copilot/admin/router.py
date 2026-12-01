"""Admin / governance API. Every /api/admin route requires the platform_admin role.

  GET /api/admin/users                 every account: persona, data scope, sign-in status, credits used today
  POST /api/admin/users                add an account (no invite code needed); they sign in with the given password
  POST /api/admin/users/{u}/password   set a new password (signs the user out everywhere)
  PATCH /api/admin/users/{u}           daily credit allowance for one user (null = the default)
  GET /api/admin/overview              usage dashboard: totals, turns per day, per user, per agent/tool
  GET /api/admin/turns                 chat turns (newest first, keyset-paginated) with their trace ids
  GET /api/admin/turns/{message_id}    one turn: question, answer, sources, tool-call audit + MLflow trace
  GET /api/admin/prompts               the registry prompts: version served, source, variables, MLflow link
  POST /api/admin/prompts/refresh      drop this process's prompt cache (agents refresh within PROMPT_CACHE_SECONDS)
  POST /api/admin/session-contexts/flush  drop every user's session context (after persona / profile edits)
  GET  /api/admin/answer-cache         answer cache: live entries, hits, settings
  POST /api/admin/answer-cache/flush   stop serving every cached answer (they are rebuilt as questions come in)

Filters (overview and turns): from, to (dates, tenant timezone, inclusive), user, persona, only.
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from retail_insights_copilot import observability as obs
from retail_insights_copilot.accounts.repository import AccountError
from retail_insights_copilot.admin.repository import ADMIN_ROLE, AdminRepository, TurnFilter
from retail_insights_copilot.infrastructure import infra
from retail_insights_copilot.prompts.registry import bundled_names, registry, variables_of

router = APIRouter(prefix="/api", tags=["admin"])


def admin_repo(request: Request) -> AdminRepository:
    return request.app.state.admin_repo


async def current_admin(request: Request) -> dict:
    user = await request.app.state.current_user(request)
    if not await admin_repo(request).has_role(user["user_id"], ADMIN_ROLE):
        raise HTTPException(403, "The admin screen needs the platform_admin role.")
    return user


Admin = Annotated[dict, Depends(current_admin)]


def turn_filter(date_from: Annotated[date | None, Query(alias="from")] = None,
                date_to: Annotated[date | None, Query(alias="to")] = None,
                user: str | None = None, persona: str | None = None,
                only: Literal["errors", "negative", "tool_errors", "traced"] | None = None) -> TurnFilter:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "'from' must be on or before 'to'.")
    return TurnFilter(date_from, date_to, user or None, persona or None, only)


Filter = Annotated[TurnFilter, Depends(turn_filter)]


class NewUser(BaseModel):
    display_name: str = Field(max_length=120)
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    timezone: str = Field("", max_length=60)


class NewPassword(BaseModel):
    password: str = Field(max_length=200)


class UserPatch(BaseModel):
    daily_credit_limit: float | None = Field(default=None, ge=0, le=10_000)


@router.get("/admin/users")
async def users(request: Request, _: Admin) -> list[dict]:
    return await request.app.state.accounts.list_users()


@router.post("/admin/users", status_code=201)
async def add_user(request: Request, _: Admin, body: NewUser) -> dict:
    try:
        return await request.app.state.accounts.create_user(
            display_name=body.display_name, email=body.email, password=body.password, tz=body.timezone,
            created_via="admin")
    except AccountError as e:
        raise HTTPException(e.status, e.message) from e


@router.post("/admin/users/{username}/password", status_code=204)
async def reset_password(request: Request, _: Admin, username: str, body: NewPassword) -> None:
    try:
        await request.app.state.accounts.set_password(username, body.password)
    except AccountError as e:
        raise HTTPException(e.status, e.message) from e


@router.patch("/admin/users/{username}", status_code=204)
async def patch_user(request: Request, _: Admin, username: str, body: UserPatch) -> None:
    async with request.app.state.pool.connection() as conn:
        r = await conn.execute("UPDATE app.users SET daily_credit_limit = %s WHERE username = %s AND account_user_id IS NULL",
                               (body.daily_credit_limit, username))
    if r.rowcount == 0:
        raise HTTPException(404, "User not found.")


@router.get("/admin/overview")
async def overview(request: Request, _: Admin, f: Filter) -> dict:
    out = await admin_repo(request).overview(f)
    out["tracing"] = {"enabled": obs.enabled(), "experiment_url": obs.experiment_url(),
                      "prompts_url": infra().prompts.ui_url()}
    return out


@router.get("/admin/turns")
async def turns(request: Request, _: Admin, f: Filter, limit: int = Query(50, ge=1, le=200),
                cursor: str | None = None) -> dict:
    page = await admin_repo(request).turns(f, limit, cursor)
    for t in page["items"]:
        t["mlflow_url"] = obs.trace_url(t["trace_id"]) if t.get("trace_id") else None
    return page


@router.get("/admin/turns/{message_id}")
async def turn(request: Request, _: Admin, message_id: str) -> dict:
    t = await admin_repo(request).turn(message_id)
    if not t:
        raise HTTPException(404, "Turn not found.")
    t["trace"], t["trace_status"] = None, "untraced"
    if t.get("trace_id"):
        if not obs.enabled():
            t["trace_status"] = "tracing_off"
        else:
            try:
                t["trace"] = await asyncio.wait_for(asyncio.to_thread(obs.get_trace, t["trace_id"]), timeout=15)
                t["trace_status"] = "ok" if t["trace"] else "pending"   # async export may still be writing it
            except Exception as e:  # noqa: BLE001 - the audit view still works without MLflow
                t["trace_status"], t["trace_error"] = "unavailable", f"{type(e).__name__}: {e}"[:300]
        t["mlflow_url"] = obs.trace_url(t["trace_id"])
        t["mlflow_session_url"] = obs.session_url(t["conversation_id"])
    return t


@router.get("/admin/prompts")
async def prompts(_: Admin) -> dict:
    """Which version of each prompt is being served, from where, and the variables it uses."""
    reg = registry()
    items = []
    for name in bundled_names():
        p = await reg.aget(name)
        items.append({"name": name, "registry_name": p.full_name, "version": p.version, "source": p.source,
                      "alias": reg.alias, "variables": variables_of(p.template), "chars": len(p.template),
                      "mlflow_url": infra().prompts.ui_url(p.full_name) if p.source != "bundled" else None})
    return {"alias": reg.alias, "namespace": reg.namespace, "cache_seconds": reg.cache_seconds,
            "registry_url": infra().prompts.ui_url(), "items": items}


@router.post("/admin/prompts/refresh", status_code=204)
async def refresh_prompts(_: Admin) -> None:
    registry().invalidate()


@router.post("/admin/session-contexts/flush")
async def flush_session_contexts(request: Request, _: Admin) -> dict:
    return {"deleted": await request.app.state.sessions.clear_all()}


@router.get("/admin/answer-cache")
async def answer_cache(request: Request, _: Admin) -> dict:
    return await request.app.state.answer_cache.stats()


@router.post("/admin/answer-cache/flush")
async def flush_answer_cache(request: Request, _: Admin) -> dict:
    return {"flushed": await request.app.state.answer_cache.flush()}
