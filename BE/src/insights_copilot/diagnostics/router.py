"""Driver-tree registry: the admin API. Every route requires the platform_admin role.

  GET    /api/admin/driver-trees                  trees + usage, and the personas that can be granted
  GET    /api/admin/driver-trees/{id}             one tree: definition (and as YAML), outline, change log, recent runs
  POST   /api/admin/driver-trees/validate         {yaml}: schema, SQL guard and a dry run of every query, no save
  PUT    /api/admin/driver-trees/{id}/definition  {yaml}: validate and save as a new version (the seed won't overwrite it)
  POST   /api/admin/driver-trees/{id}/enabled     {enabled}
  PUT    /api/admin/driver-trees/{id}/personas    {personas}: which personas may use it (none = nobody)
  POST   /api/admin/driver-trees/{id}/test        walk it under chosen scope units, period and baseline (not recorded as usage)
"""

from __future__ import annotations

from typing import Literal

import yaml
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from insights_copilot.admin.router import Admin
from insights_copilot.diagnostics.engine import Diagnoser, DiagnosisError
from insights_copilot.diagnostics.repository import (
    TreeRegistry,
    check_tree_sql,
    usecase_words,
)
from insights_copilot.diagnostics.tree import DriverTree, parse_tree, tree_yaml
from insights_copilot.mcp_servers.common import scoped_query
from insights_copilot.security.scope import UserScope, all_scope_ids
from insights_copilot.security.sql_guard import check_sql

router = APIRouter(prefix="/api/admin/driver-trees", tags=["admin"])


def reg(request: Request) -> TreeRegistry:
    return request.app.state.trees


def to_yaml(definition: dict) -> str:
    return tree_yaml(definition)


class YamlBody(BaseModel):
    yaml: str = Field(min_length=10, max_length=200_000)


class EnabledBody(BaseModel):
    enabled: bool


class PersonasBody(BaseModel):
    personas: list[str] = Field(default_factory=list, max_length=20)


class TestBody(BaseModel):
    focus_first: int
    focus_last: int
    baseline: Literal["default", "previous", "rest", "peers"] = "default"
    scope_ids: list[str] = Field(default_factory=list, max_length=50)
    start_node: str | None = None


async def _tenant(request: Request, admin: dict) -> str:
    return await reg(request).tenant_of(admin["user_id"])


async def _existing(request: Request, admin: dict, tree_id: str) -> tuple[str, dict]:
    tenant = await _tenant(request, admin)
    try:
        t = await reg(request).get(tenant, tree_id)
    except Exception:  # noqa: BLE001 - a malformed id is a 404 too
        t = None
    if not t:
        raise HTTPException(404, "No such driver tree")
    return tenant, t


async def _validate(request: Request, text: str) -> tuple[DriverTree | None, list[str]]:
    """Schema -> SQL guard -> dry run of every query (LIMIT 0). Returns the tree and the problems found."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        return None, [f"Not valid YAML: {e}"]
    if not isinstance(data, dict):
        return None, ["The definition must be a YAML mapping (key, name, sources, root, ...)."]
    try:
        tree = parse_tree(data)
    except ValidationError as e:
        return None, [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()]
    except ValueError as e:
        return None, [str(e)]
    problems = check_tree_sql(tree, await reg(request).tenant_tables())
    if not problems:
        problems = await reg(request).dry_run(tree)
    return tree, problems


def _outline(tree: DriverTree) -> list[dict]:
    """Flat node list for the blueprint view (the same shape the chat's tree diagram reads, without numbers)."""
    out: list[dict] = []

    def walk(n, parent, relation, depth):
        op = {"root": "", "multiplicative": "×" if n.exponent == 1 else "÷", "additive": "+" if n.sign == 1 else "−",
              "mix": "mix", "rate": "rate", "influence": "~"}[relation]
        out.append({"id": n.id, "parent": parent, "relation": relation, "op": op, "depth": depth, "label": n.label,
                    "unit": n.unit, "direction": n.direction, "kpi": n.kpi, "guidance": n.guidance,
                    "description": n.description, "knowledge_refs": n.knowledge_refs, "segments_by": n.segments,
                    "effect": n.effect if relation == "influence" else None, "status": "blueprint"})
        for c in n.children:
            walk(c, n.id, c.component or n.decomposition, depth + 1)
        for d in n.drivers:
            walk(d, n.id, "influence", depth + 1)
    walk(tree.root, None, "root", 0)
    return out


@router.get("")
async def list_trees(request: Request, admin: Admin) -> dict:
    tenant = await _tenant(request, admin)
    return {"trees": await reg(request).list(tenant), "personas": await reg(request).personas(tenant)}


@router.get("/{tree_id}")
async def get_tree(request: Request, admin: Admin, tree_id: str) -> dict:
    _, t = await _existing(request, admin, tree_id)
    outline = []
    try:
        outline = _outline(parse_tree(t["definition"]))
    except Exception:  # noqa: BLE001 - shown as YAML only
        pass
    return {**t, "yaml": to_yaml(t["definition"]), "outline": outline,
            "events": await reg(request).events(t["tree_id"]), "recent_runs": await reg(request).recent_runs(t["tree_key"])}


@router.post("/validate")
async def validate(request: Request, admin: Admin, body: YamlBody) -> dict:
    tree, problems = await _validate(request, body.yaml)
    return {"ok": tree is not None and not problems, "problems": problems,
            "outline": _outline(tree) if tree else [], "tree_key": tree.key if tree else None}


@router.put("/{tree_id}/definition")
async def save_definition(request: Request, admin: Admin, tree_id: str, body: YamlBody) -> dict:
    tenant, t = await _existing(request, admin, tree_id)
    tree, problems = await _validate(request, body.yaml)
    if tree is None or problems:
        raise HTTPException(422, "Not saved: " + " | ".join(problems))
    if tree.key != t["tree_key"]:
        raise HTTPException(422, f"Not saved: the key can't change (it is '{t['tree_key']}').")
    version = await reg(request).save_definition(tenant, t["tree_id"], tree, admin["user_id"])
    return {"version": version}


@router.post("/{tree_id}/enabled")
async def set_enabled(request: Request, admin: Admin, tree_id: str, body: EnabledBody) -> dict:
    tenant, t = await _existing(request, admin, tree_id)
    await reg(request).set_enabled(tenant, t["tree_id"], body.enabled, admin["user_id"])
    return {"enabled": body.enabled}


@router.put("/{tree_id}/personas")
async def set_personas(request: Request, admin: Admin, tree_id: str, body: PersonasBody) -> dict:
    tenant, t = await _existing(request, admin, tree_id)
    known = {p["persona_code"] for p in await reg(request).personas(tenant)}
    unknown = [p for p in body.personas if p not in known]
    if unknown:
        raise HTTPException(422, f"Unknown persona(s): {', '.join(unknown)}")
    return {"personas": await reg(request).set_personas(tenant, t["tree_id"], body.personas, admin["user_id"])}


@router.post("/{tree_id}/test")
async def test(request: Request, admin: Admin, tree_id: str, body: TestBody) -> dict:
    """Walk the tree as the Diagnostic Analyst would, under the given scope units (default: every unit of the
    tenant), with the least-privilege role and row-level security."""
    _, t = await _existing(request, admin, tree_id)
    tree = parse_tree(t["definition"])
    async with request.app.state.pool.connection() as conn:
        scope_ids = await all_scope_ids(conn)
    focus = [s for s in body.scope_ids if s in scope_ids] or None
    scope = UserScope(user_id=admin["user_id"], username=admin.get("username", "admin"),
                      display_name=admin.get("display_name", "Admin"), persona="platform_admin",
                      access_level="", group_id="", scope_ids=tuple(scope_ids))
    allowed = await reg(request).tenant_tables()

    async def run(sql: str) -> list[dict]:
        checked = check_sql(sql, allowed)
        _, out, _ = await scoped_query(request.app.state.agent_pool, scope, checked.sql)
        return out
    d = Diagnoser(tree, run, scope_ids, usecase_words())
    try:
        w = await d.window(body.focus_first, body.focus_last,
                           None if body.baseline == "default" else body.baseline, scope_ids=focus)
        return await d.diagnose(w, body.start_node or None)
    except (DiagnosisError, PermissionError) as e:
        raise HTTPException(422, str(e)) from e
