"""The role guide's API: what a person can do and ask in the copilot, for the use case and persona they are in.

  GET /api/about                     public: the home page visitors see before signing in (what the copilot is,
                                     how it helps, what it can answer, who it is for)
  GET /api/usecases                  the use cases this deployment serves (the landing page's use-case picker)
  GET /api/me/guide                  the signed-in persona's guide: scope, data period, what they can ask (one entry
                                     per capability, with example questions), the data they can query, the knowledge
                                     documents they can read, models and driver trees they may use, and what is out
                                     of bounds
  GET /api/me/guide/sops/{sop_id}    one knowledge document, every section (number, heading, text), for reading in
                                     the guide and in the chat's document viewer
  GET /api/me/guide/data/{table}     a preview of one table: the first rows the person may see

Nothing here is written for one use case: names and wording come from the use-case profile (usecase.yaml), the
persona seed, the Agent Cards and the registries. Example questions per persona are optional in the profile
(`guide.personas.<persona>.examples.<agent>`); without them the Agent Cards' skill examples are used.

Access is the same as in a chat: documents and rows are read through the MCP servers with the person's identity, so
row-level security and the documents' readable-by lists apply. The API acts as an MCP host, as /api/me/kpis does.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from langchain_mcp_adapters.client import MultiServerMCPClient

from retail_insights_copilot.config import settings
from retail_insights_copilot.prompts.usecase import UseCase, usecase
from retail_insights_copilot.security.scope import internal_headers

router = APIRouter(tags=["guide"])
PREVIEW_ROWS = 25
# The capabilities the guide describes, in the order shown; key = the agent's key (its Agent Card).
CAPABILITIES = ("data_analyst", "diagnostic_analyst", "sop_advisor", "scenario_analyst", "viz_designer",
                "report_builder", "document_analyst")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


async def _user(request: Request) -> dict:
    return await request.app.state.current_user(request)


User = Annotated[dict, Depends(_user)]


def _persona(user: dict) -> str:
    if not user.get("default_persona"):
        raise HTTPException(409, "Choose a role first.")
    return user["default_persona"]


async def _tool(user: dict, server: str, url: str, tool: str, args: dict | None = None) -> Any:
    """Call one MCP tool as the user (their identity and persona travel in the headers)."""
    client = MultiServerMCPClient({server: {"transport": "streamable_http", "url": url,
                                            "headers": internal_headers(user["user_id"], user["default_persona"])}})
    async with client.session(server) as session:
        r = await session.call_tool(tool, args or {})
    if r.isError:
        raise HTTPException(404, (r.content[0].text if r.content else "Not available")[:300])
    return r.structuredContent or json.loads(r.content[0].text)


def _usecase_entry(organization: str | None = None, uc: UseCase | None = None) -> dict:
    uc = uc or usecase()
    c, meta = uc.context, uc.raw.get("usecase") or {}
    return {"key": str(meta.get("key") or uc.path.stem),
            "label": str(meta.get("label") or c.get("domain_description") or uc.path.stem),
            "name": c.get("assistant_name") or "Copilot",
            "organization": c.get("organization_name") or organization or "",
            "description": c.get("organization_description") or "",
            "domain": c.get("domain_description") or "",
            "data_period": c.get("data_period") or "",
            "active": True}


def about_content(uc: UseCase, organization: str | None, roles: list[dict]) -> dict:
    """The home page, from the use-case profile only: `home` (headline, summary, benefits), the Agent Cards (what
    people can ask, one example each) and the roles (persona names and descriptions). Empty values are left for the
    page to skip, so a profile without a `home` section still gets a working page."""
    home, c = uc.raw.get("home") or {}, uc.context
    blurbs = home.get("capabilities") or {}     # a visitor-facing line per agent key; else the card's first sentence
    capabilities = []
    for key in CAPABILITIES:
        card = uc.card(key)
        if not card.get("name"):
            continue
        examples = [str(q) for sk in card.get("skills") or [] for q in sk.get("examples") or []]
        description = " ".join(str(blurbs.get(key) or "").split())
        if not description:
            first = " ".join(str(card.get("description") or "").split()).split(". ")[0].rstrip(".")
            description = f"{first}." if first else ""
        capabilities.append({"key": key, "name": str(card["name"]), "description": description,
                             "example": examples[0] if examples else ""})
    return {
        "usecase": _usecase_entry(organization, uc),
        "headline": str(home.get("headline") or "").strip(),
        "summary": " ".join(str(home.get("summary") or "").split()),
        "benefits": [{"title": str(b.get("title") or "").strip(), "text": " ".join(str(b.get("text") or "").split())}
                     for b in home.get("benefits") or [] if isinstance(b, dict) and b.get("title")],
        "capabilities": capabilities,
        "roles": [{"name": r["name"], "description": " ".join((r.get("description") or "").split())} for r in roles],
        "knowledge_name": c.get("knowledge_name") or "",
    }


@router.get("/api/about")
async def about(request: Request) -> dict:
    """Public (no sign-in): the page someone sees when they open a shared link. It says only what the profile and
    the persona seed say; no user, scope or data rows. The organization and roles are read when the deployment has
    one tenant, and left out otherwise (or when the database is unreachable)."""
    organization, roles = None, []
    try:
        async with request.app.state.pool.connection() as conn:
            tenants = await (await conn.execute("SELECT tenant_id, tenant_name FROM app.tenants LIMIT 2")).fetchall()
            if len(tenants) == 1:
                organization = tenants[0]["tenant_name"]
                roles = [{"name": r["display_name"], "description": r["description"]} for r in await (await conn.execute(
                    "SELECT display_name, description FROM app.personas WHERE tenant_id = %s AND is_active "
                    "ORDER BY created_at, display_name", (tenants[0]["tenant_id"],))).fetchall()]
    except Exception:  # noqa: BLE001 - the home page still opens from the profile alone
        pass
    return about_content(usecase(), organization, roles)


@router.get("/api/usecases")
async def usecases(request: Request, user: User) -> list[dict]:
    """The use cases this deployment serves. Today one profile is loaded (USECASE_FILE); the list shape lets the
    landing page offer several when more are configured."""
    async with request.app.state.pool.connection() as conn:
        t = await (await conn.execute("SELECT tenant_name FROM app.tenants WHERE tenant_id = %s",
                                      (user["tenant_id"],))).fetchone()
    return [_usecase_entry(t["tenant_name"] if t else None)]


def _examples(persona: str, key: str, card: dict) -> list[str]:
    """Example questions for one capability: the persona's own from the profile, else the Agent Card's."""
    guide = (usecase().raw.get("guide") or {}).get("personas", {}).get(persona, {})
    own = (guide.get("examples") or {}).get(key)
    if own is not None:
        return [str(q) for q in own]
    return [str(q) for sk in card.get("skills") or [] for q in sk.get("examples") or []]


@router.get("/api/me/guide")
async def my_guide(request: Request, user: User) -> dict:
    persona = _persona(user)
    ctx, _ = await request.app.state.sessions.get(user, persona)
    v = ctx.get("vars") or {}
    s = settings()
    agents = {a.key: a for a in await request.app.state.directory.all()}
    models = await request.app.state.models.available_for_user(user["user_id"], persona)
    trees = await request.app.state.trees.available_for_user(user["user_id"], persona)
    profile = usecase()

    # what the orchestrator offers this persona (copilot/orchestrator.py: models and trees only when granted)
    offered = {k for k in agents if (k != "scenario_analyst" or models) and (k != "diagnostic_analyst" or trees)}
    capabilities = []
    for key in CAPABILITIES:
        if key not in offered:
            continue
        a, card = agents[key], profile.card(key)
        capabilities.append({"key": key, "name": a.card.name, "description": " ".join(a.card.description.split()),
                             "skills": [{"name": sk.name, "description": sk.description} for sk in a.card.skills],
                             "examples": _examples(persona, key, card)})

    try:
        sops = (await _tool(user, "sop", s.mcp_sop_url, "list_sops")).get("documents", [])
    except Exception:  # noqa: BLE001 - the guide still opens without the knowledge base
        sops = []
    try:
        catalog = await _tool(user, "tenant", s.mcp_tenant_url, "get_data_catalog")
    except Exception:  # noqa: BLE001
        catalog = {"tables": []}

    guide = (profile.raw.get("guide") or {}).get("personas", {}).get(persona, {})
    return {
        "usecase": _usecase_entry(v.get("organization_name")),
        "persona": {"code": persona, "name": v.get("persona_name") or persona,
                    "description": v.get("persona_description") or "", "review_cadence": v.get("review_cadence") or "",
                    "tips": [str(t) for t in guide.get("tips") or []]},
        "scope": {"label": v.get("data_scope") or "", "unit": v.get("scope_unit") or "items",
                  "items": [{"id": st["store_id"], "name": st.get("store_name") or st["store_id"]}
                            for st in user.get("stores") or []]},
        "data_period": v.get("data_period") or "", "calendar": v.get("calendar_notes") or "",
        "data_topics": v.get("data_topics") or "",
        "knowledge": {"name": v.get("knowledge_name") or "documents", "short": v.get("knowledge_short") or "document"},
        "starter_questions": ctx.get("starter_questions", []),
        "capabilities": capabilities,
        "documents": [{"id": d["sop_id"], "title": d["title"], "version": d.get("version"),
                       "effective_date": d.get("effective_date"), "owner": d.get("owner"),
                       "applies_to": d.get("applies_to") or [], "related_kpis": d.get("related_kpis") or [],
                       "sections": d.get("sections") or []} for d in sops],
        "tables": [{"name": t["name"], "description": (t.get("description") or "").split(". ")[0],
                    "scoped": bool(t.get("store_scoped")),
                    "columns": [{"name": c["name"], "type": c["type"], "description": c.get("description") or ""}
                                for c in t.get("columns", [])]} for t in catalog.get("tables", [])],
        "models": [{"name": m["name"], "kind": m["kind"], "description": m.get("description") or ""} for m in models],
        "trees": [{"name": t["name"], "kpis": t.get("kpi_codes") or [], "description": t.get("description") or ""}
                  for t in trees],
        "out_of_scope": v.get("out_of_scope_topics") or "",
    }


@router.get("/api/me/guide/sops/{sop_id}")
async def guide_sop(sop_id: str, user: User) -> dict:
    """A whole knowledge document the persona may read: each top-level section in order (subsections included)."""
    _persona(user)
    s = settings()
    docs = (await _tool(user, "sop", s.mcp_sop_url, "list_sops")).get("documents", [])
    doc = next((d for d in docs if d["sop_id"].upper() == sop_id.upper()), None)
    if not doc:
        raise HTTPException(404, "That document isn't available to your role.")
    tops = list(dict.fromkeys(str(x["section"]).split(".")[0] for x in doc.get("sections") or [] if x.get("section")))
    sections = []
    for top in tops:
        sec = await _tool(user, "sop", s.mcp_sop_url, "get_sop_section", {"sop_id": doc["sop_id"], "section": top})
        # the section's own heading ("5. Procedure" -> "Procedure"): the second step of the first part's heading path
        path = str((sec.get("citation") or {}).get("heading_path") or "").split(" › ")
        title = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", path[1]).strip() if len(path) > 1 else ""
        sections.append({"section": top, "title": title, "content": sec.get("content", "")})
    return {"id": doc["sop_id"], "title": doc["title"], "version": doc.get("version"),
            "effective_date": doc.get("effective_date"), "owner": doc.get("owner"), "sections": sections}


@router.get("/api/me/guide/data/{table}")
async def guide_data(table: str, user: User) -> dict:
    """The first rows of one table the persona can query (row-level security applies, as in a chat)."""
    _persona(user)
    s = settings()
    catalog = await _tool(user, "tenant", s.mcp_tenant_url, "get_data_catalog")
    names = {t["name"] for t in catalog.get("tables", [])}
    if not _IDENT.match(table) or table not in names:
        raise HTTPException(404, "Unknown table.")
    data = await _tool(user, "tenant", s.mcp_tenant_url, "run_sql",
                       {"sql": f"SELECT * FROM {table} LIMIT {PREVIEW_ROWS}", "purpose": f"Preview of {table}"})
    return {"table": table, "columns": data.get("columns", []), "rows": data.get("rows", []),
            "limit": PREVIEW_ROWS}
