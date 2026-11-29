"""Verified queries: the admin review queue. Every route requires the platform_admin role.

  GET  /api/admin/verified-queries?status=     the queue (candidates first) + counts and the verified hit rate
  GET  /api/admin/verified-queries/{id}        one query: template, parameters, evidence, recent uses
  POST /api/admin/verified-queries/candidates  flag a run_sql call from a turn's audit log {tool_call_id}
  POST /api/admin/verified-queries/import      add every 👍 answer's cited SQL so far (idempotent)
  PUT  /api/admin/verified-queries/{id}        save the draft (not for approved queries: use approve)
  POST /api/admin/verified-queries/{id}/check  check a template; optionally test-run it under the source's scope
  POST /api/admin/verified-queries/{id}/draft  LLM proposal: name, questions, parameterised template (not saved)
  POST /api/admin/verified-queries/{id}/approve  save + embed the questions + serve it (version + 1)
  POST /api/admin/verified-queries/{id}/status   reject a candidate, retire an approved query, or reopen
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints

from retail_insights_copilot.admin.router import Admin
from retail_insights_copilot.config import settings
from retail_insights_copilot.llm import aembed
from retail_insights_copilot.mcp_servers.common import scoped_query
from retail_insights_copilot.security.scope import UserScope
from retail_insights_copilot.security.sql_guard import SqlRejected, check_sql
from retail_insights_copilot.verified.draft import draft as llm_draft
from retail_insights_copilot.verified.repository import STATUSES, VerifiedQueryRepository
from retail_insights_copilot.verified.template import (TemplateCheck, TemplateError, check_template, parse_params,
                                                       render, resolve_values)

log = logging.getLogger("verified")
router = APIRouter(prefix="/api/admin/verified-queries", tags=["admin"])
TEST_ROWS = 50
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


class QueryFields(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    questions: list[Question] = Field(default_factory=list, max_length=12)
    sql_template: str = Field(min_length=1, max_length=20000)
    parameters: list[dict[str, Any]] = Field(default_factory=list, max_length=12)
    personas: list[str] = Field(default_factory=list, max_length=20)


class CheckBody(QueryFields):
    values: dict[str, Any] = Field(default_factory=dict)
    run: bool = True


class ApproveBody(QueryFields):
    note: str | None = Field(default=None, max_length=1000)


class StatusBody(BaseModel):
    status: Literal["rejected", "retired", "candidate"]
    note: str | None = Field(default=None, max_length=1000)


class FlagBody(BaseModel):
    tool_call_id: str


def vq(request: Request) -> VerifiedQueryRepository:
    return request.app.state.verified


def _uuid(v: str) -> str:
    try:
        return str(uuid.UUID(v))
    except ValueError as e:
        raise HTTPException(404, "Verified query not found.") from e


async def _existing(request: Request, query_id: str) -> dict:
    q = await vq(request).get(_uuid(query_id))
    if not q:
        raise HTTPException(404, "Verified query not found.")
    return q


async def _check(request: Request, body: QueryFields) -> tuple[dict, TemplateCheck]:
    """The fields normalised for storage, and the template check."""
    repo = vq(request)
    try:
        params = parse_params(body.parameters)
    except TemplateError as e:
        return body.model_dump(), TemplateCheck(ok=False, errors=[str(e)])
    known = {p["persona_code"] for p in await repo.personas()}
    check = check_template(body.sql_template, params, await repo.allowed_tables(), await repo.store_ids())
    if bad := [p for p in body.personas if p not in known]:
        check.errors.append(f"Unknown persona: {', '.join(bad)}.")
        check.ok = False
    fields = {**body.model_dump(), "parameters": [p.to_dict() for p in params], "tables": check.tables,
              "questions": list(dict.fromkeys(body.questions))}
    return fields, check


@router.get("")
async def list_queries(request: Request, _: Admin, status: str | None = None) -> dict:
    if status and status not in STATUSES:
        raise HTTPException(422, f"status must be one of {', '.join(STATUSES)}.")
    repo = vq(request)
    return {"items": await repo.list(status), "stats": await repo.stats(), "personas": await repo.personas()}


@router.get("/{query_id}")
async def get_query(request: Request, _: Admin, query_id: str) -> dict:
    q = await _existing(request, query_id)
    q["scope"] = await vq(request).source_scope(q["query_id"])
    return q


@router.post("/candidates", status_code=201)
async def flag(request: Request, admin: Admin, body: FlagBody) -> dict:
    try:
        qid, created = await vq(request).flag(str(uuid.UUID(body.tool_call_id)), admin["user_id"])
    except ValueError as e:
        raise HTTPException(422, str(e) if "run_sql" in str(e) else "Invalid tool call id.") from e
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    return {"query_id": qid, "created": created}


@router.post("/import")
async def import_feedback(request: Request, _: Admin) -> dict:
    return {"created": await vq(request).import_feedback()}


@router.put("/{query_id}")
async def save(request: Request, _: Admin, query_id: str, body: QueryFields) -> dict:
    q = await _existing(request, query_id)
    if q["status"] == "approved":
        raise HTTPException(409, "This query is being served. Change it with “Save & approve” (a new version).")
    fields, check = await _check(request, body)
    await vq(request).save(q["query_id"], fields)
    return {"check": check.to_dict()}


@router.post("/{query_id}/check")
async def check(request: Request, _: Admin, query_id: str, body: CheckBody) -> dict:
    """Check the template; with `run`, render it with `values` (else defaults) and run it under the row-level
    security scope of the user whose answer it came from, so the admin sees what that user would see."""
    q = await _existing(request, query_id)
    _, c = await _check(request, body)
    out: dict[str, Any] = {"check": c.to_dict()}
    if not (body.run and c.ok):
        return out
    src = await vq(request).source_scope(q["query_id"])
    if not src or not src.get("data_scope"):
        out["run_error"] = "No recorded data scope to test with (the source answer has no tool-call audit)."
        return out
    try:
        params = parse_params(body.parameters)
        values = resolve_values(params, body.values)
        sql_text = check_sql(render(body.sql_template, params, values), await vq(request).allowed_tables()).sql
    except (TemplateError, SqlRejected) as e:
        out["run_error"] = str(e)
        return out
    scope = UserScope(src["user_id"], src["username"], src["display_name"], src["persona_code"],
                      src.get("access_level") or "STORE", src.get("district_id") or "", tuple(src["data_scope"]))
    t0 = time.perf_counter()
    try:
        cols, rows, truncated = await scoped_query(request.app.state.agent_pool, scope, sql_text, limit=TEST_ROWS)
    except Exception as e:  # noqa: BLE001 - show the database error to the admin
        out["run_error"] = getattr(getattr(e, "diag", None), "message_primary", None) or str(e)
        out["sql"] = sql_text
        return out
    out.update(sql=sql_text, values=values, columns=cols, rows=rows, truncated=truncated,
               duration_ms=int((time.perf_counter() - t0) * 1000),
               scope={"username": src["username"], "persona": src["persona_code"], "stores": src["data_scope"]})
    return out


@router.post("/{query_id}/draft")
async def draft(request: Request, _: Admin, query_id: str) -> dict:
    q = await _existing(request, query_id)
    try:
        d = await llm_draft(q, await vq(request).store_ids())
    except TemplateError as e:
        raise HTTPException(502, str(e)) from e
    except Exception as e:  # noqa: BLE001 - the LLM gateway may be down; the admin can still edit by hand
        log.exception("draft failed for %s", q["query_id"])
        raise HTTPException(502, f"The draft could not be generated ({type(e).__name__}).") from e
    _, c = await _check(request, QueryFields(**{k: d[k] for k in ("name", "description", "questions",
                                                                   "sql_template", "parameters")},
                                             personas=q.get("personas") or []))
    return {"draft": d, "check": c.to_dict()}


@router.post("/{query_id}/approve")
async def approve(request: Request, admin: Admin, query_id: str, body: ApproveBody) -> dict:
    q = await _existing(request, query_id)
    fields, c = await _check(request, body)
    if not (body.name or "").strip():
        c.errors.append("Give the query a name.")
    if not fields["questions"]:
        c.errors.append("Add at least one example question it answers (agents find it by these).")
    if c.errors:
        raise HTTPException(422, "Fix this before approving: " + " ".join(c.errors))
    texts = fields["questions"] + [f"{body.name}. {body.description or ''}".strip()]
    try:
        vectors = await aembed(texts)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Could not embed the questions ({type(e).__name__}); try again.") from e
    if any(len(v) != settings().embedding_dims for v in vectors):
        raise HTTPException(500, "Embedding size doesn't match EMBEDDING_DIMS.")
    version = await vq(request).approve(q["query_id"], fields, list(zip(texts, vectors)), admin["user_id"], body.note)
    return {"version": version, "check": c.to_dict()}


@router.post("/{query_id}/status", status_code=204)
async def set_status(request: Request, admin: Admin, query_id: str, body: StatusBody) -> None:
    q = await _existing(request, query_id)
    allowed = {"rejected": {"candidate"}, "retired": {"approved"}, "candidate": {"rejected", "retired"}}
    if q["status"] not in allowed[body.status]:
        raise HTTPException(409, f"A {q['status']} query can't be moved to {body.status}.")
    await vq(request).set_status(q["query_id"], body.status, admin["user_id"], body.note)
