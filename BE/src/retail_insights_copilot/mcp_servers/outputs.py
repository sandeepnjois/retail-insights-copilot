"""MCP server `outputs`: turns a conversation into files: documents (DOCX, PDF, Markdown), decks (PPTX),
spreadsheets (XLSX, CSV), infographics and generated images (PNG).

    Report Builder (A2A) ──MCP──► get_material   what the user has seen in this chat (answers, sources, charts)
                                  read_skill     format know-how, loaded only when needed (deck, document, ...)
                                  read_source    more rows of a source
                                  create_document / create_deck / create_infographic / export_data
                                  generate_image
                                       │ validate against the material (references, invented numbers)
                                       │ render (outputs/ renderers) ──► object store + app.generated_files
                                       ▼
                                  {"file": {...}}  → shown in the chat as a download card, kept in the library

Scope: the user and the conversation come from the trusted headers set by the API (X-User-Id,
X-Conversation-Id, X-Message-Id), never from the LLM. Material is read from that user's conversation only (its
saved messages, plus this turn's sources staged in Redis by the orchestrator), so a file can only contain data
the user was already shown under their own access.

Skills: the format guidance (`skill_<name>` prompts in the MLflow Prompt Registry, generic templates) is
progressive: the agent sees a one-line index and reads a skill's body when it needs it.

Run:  uv run python -m retail_insights_copilot.mcp_servers.outputs      (http://127.0.0.1:8104/mcp)
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import uuid
from typing import Literal

from redis.asyncio import Redis

from retail_insights_copilot import observability as obs
from retail_insights_copilot.mcp_servers.common import Context, caller, new_server, pools, serve, settings
from retail_insights_copilot.outputs import images as image_gen
from retail_insights_copilot.outputs.brand import brand
from retail_insights_copilot.outputs.material import Material, MaterialBuilder
from retail_insights_copilot.outputs.model import DeckSpec, DocumentSpec, InfographicSpec
from retail_insights_copilot.outputs.repository import OutputRepository
from retail_insights_copilot.outputs.studio import Rendered, SpecRejected, Studio
from retail_insights_copilot.outputs.text import safe_filename
from retail_insights_copilot.prompts.registry import registry
from retail_insights_copilot.security.scope import HDR_CONV, HDR_MSG
from retail_insights_copilot.uploads import storage

log = logging.getLogger("mcp.outputs")

SKILLS = {   # name -> when to read it (the index the agent sees; bodies are registry prompts skill_<name>)
    "document": "Reports, summaries, briefs and memos (DOCX / PDF / Markdown): structure, executive summary, "
                "which blocks to use.",
    "deck": "Slide decks (PPTX): storyline, one message per slide, layouts, speaker notes.",
    "spreadsheet": "Excel and CSV exports of the data: which sources, sheet naming.",
    "infographic": "One-page visual summaries (PNG): headline numbers, one chart, takeaways.",
    "image": "Generated images and illustrations: what they may and may not show, prompt writing.",
}
STAGE_KEY = "outputs:turn:{message_id}"           # this turn's sources + charts, written by the orchestrator
ATTEMPT_KEY = "outputs:attempts:{message_id}:{tool}"

mcp = new_server("outputs", instructions=(
    "Create files from the user's conversation: documents, decks, spreadsheets, infographics and images. "
    "Read get_material first; reference sources (D#), charts (C#) and images (I#) by id."))

_redis: Redis | None = None


def redis() -> Redis:
    global _redis
    if _redis is None:
        _redis = Redis.from_url(settings().redis_url, decode_responses=True)
    return _redis


def repo(ctx: Context) -> OutputRepository:
    return OutputRepository(pools(ctx).meta)


def _ids(ctx: Context) -> tuple[str, str]:
    req = ctx.request_context.request
    return req.headers.get(HDR_CONV, ""), req.headers.get(HDR_MSG, "")


async def _material(ctx: Context) -> tuple[Material, object, str, str]:
    scope = await caller(ctx)
    cid, mid = _ids(ctx)
    r = repo(ctx)
    conv = await r.conversation(cid, scope.user_id) if cid else None
    mb = MaterialBuilder(conv["title"] if conv and conv.get("title") else "")
    if conv:
        mb.add_messages(await r.thread(cid))
    staged = await redis().get(STAGE_KEY.format(message_id=mid)) if mid else None
    mb.add_staged(json.loads(staged) if staged else None)
    if conv:
        mb.add_images(await r.images(cid, scope.user_id))
    return mb.build(), scope, (cid if conv else ""), mid


async def _attempt(mid: str, tool: str) -> int:
    """How many times this turn already asked for this tool (unsupported numbers are tolerated from the 3rd)."""
    if not mid:
        return 0
    key = ATTEMPT_KEY.format(message_id=mid, tool=tool)
    n = await redis().incr(key)
    await redis().expire(key, 3600)
    return n - 1


def _load_image(key: str) -> bytes:
    return storage.get_bytes(key)


async def _save(ctx: Context, scope, cid: str, mid: str, f: Rendered) -> dict:
    file_id = str(uuid.uuid4())
    tenant_id = await repo(ctx).tenant_of(scope.user_id)
    key = f"tenants/{tenant_id}/users/{scope.user_id}/outputs/{file_id}/{f.filename}"
    await storage.aput_bytes(key, f.data, f.content_type, {"file-id": file_id, "kind": f.kind})
    row = await repo(ctx).create(file_id=file_id, tenant_id=tenant_id, user_id=scope.user_id,
                                 conversation_id=cid, message_id=mid, kind=f.kind, fmt=f.format, title=f.title,
                                 filename=f.filename, content_type=f.content_type, size=len(f.data),
                                 bucket=storage.bucket(), key=key, spec=f.spec, source_ids=f.source_ids, meta=f.meta)
    obs.annotate({"output.file_id": file_id, "output.format": f.format, "output.bytes": len(f.data)})
    return row


def _studio(m: Material) -> Studio:
    return Studio(m, brand(), _load_image, max_slides=settings().output_max_slides)


def _describe(f: dict) -> str:
    meta = f.get("meta") or {}
    size = (f"{meta['slides']} slides" if "slides" in meta else f"{meta['pages']} pages" if "pages" in meta
            else f"{meta['sheets']} sheets, {meta['rows']} rows" if "sheets" in meta
            else f"{meta['rows']} rows" if "rows" in meta else f"{meta.get('width')}x{meta.get('height')}px"
            if "width" in meta else "")
    warn = " (some numbers could not be matched to the data; flagged on the file)" if meta.get("unverified_numbers") else ""
    return f"{f['filename']} ({f['format'].upper()}{', ' + size if size else ''}){warn}"


async def _render(ctx: Context, tool: str, make) -> dict:
    m, scope, cid, mid = await _material(ctx)
    attempt = await _attempt(mid, tool)
    try:
        rendered = await asyncio.to_thread(make, _studio(m), attempt)
    except SpecRejected as e:
        raise ValueError(str(e)) from None
    files = [await _save(ctx, scope, cid, mid, f) for f in (rendered if isinstance(rendered, list) else [rendered])]
    return {"files": files, "created": [_describe(f) for f in files],
            "note": "The files are shown to the user as download cards with your answer."}


# -- tools --------------------------------------------------------------------------------------------------
@mcp.tool(title="Material")
async def get_material(ctx: Context) -> dict:
    """What you can build from: the conversation's questions and answers, its data sources (D#), passages (S#, U#),
    the charts the user saw (C#), generated images (I#), and the format skills you can read."""
    m, _, _, _ = await _material(ctx)
    return {"material": m.digest(), "skills": SKILLS, "images_enabled": bool(settings().image_model),
            "limits": {"max_slides": settings().output_max_slides, "images_per_turn": settings().images_per_turn},
            "brand": brand().name}


@mcp.tool(title="Skill")
async def read_skill(ctx: Context, name: Literal["document", "deck", "spreadsheet", "infographic", "image"]) -> dict:
    """Read the guidance for one output format before you create it."""
    p = await registry().aget(f"skill_{name}")
    obs.link_prompts([p.ref])
    return {"skill": name, "guidance": p.template, "prompt": p.ref}


@mcp.tool(title="Source")
async def read_source(ctx: Context, source_id: str, offset: int = 0, limit: int = 50) -> dict:
    """More rows of a data source (the material shows only a sample)."""
    m, _, _, _ = await _material(ctx)
    s = m.sources.get(source_id)
    if not s:
        raise ValueError(f"Unknown source '{source_id}'. Sources: {', '.join(m.sources) or 'none'}.")
    limit = max(1, min(limit, 200))
    return {"source_id": s.id, "title": s.title, "columns": s.columns, "row_count": len(s.rows),
            "rows": s.rows[offset:offset + limit], "excerpt": s.excerpt or None}


@mcp.tool(title="Document")
async def create_document(ctx: Context, document: DocumentSpec,
                          formats: list[Literal["docx", "pdf", "md"]] = ["docx"]) -> dict:  # noqa: B006
    """Create a document (report, summary, brief) in one or more formats from one document model."""
    return await _render(ctx, "create_document", lambda st, a: st.document(document, list(formats), a))


@mcp.tool(title="Deck")
async def create_deck(ctx: Context, deck: DeckSpec) -> dict:
    """Create a slide deck (PPTX). New charts become native, editable PowerPoint charts."""
    return await _render(ctx, "create_deck", lambda st, a: st.deck(deck, a))


@mcp.tool(title="Infographic")
async def create_infographic(ctx: Context, infographic: InfographicSpec) -> dict:
    """Create a one-page infographic (PNG): headline numbers, one chart, takeaways, sources."""
    return await _render(ctx, "create_infographic", lambda st, a: st.infographic(infographic, a))


@mcp.tool(title="Export")
async def export_data(ctx: Context, source_ids: list[str], format: Literal["xlsx", "csv"] = "xlsx",  # noqa: A002
                      title: str = "") -> dict:
    """Export data sources as an Excel workbook (one formatted sheet per source + an About sheet) or CSV files."""
    return await _render(ctx, "export_data", lambda st, a: st.data(source_ids, format, title))


@mcp.tool(title="Image")
async def generate_image(ctx: Context, prompt: str, title: str,
                         aspect: Literal["square", "landscape", "portrait"] = "landscape") -> dict:
    """Generate an illustration (PNG) with the image model. Never for charts, numbers or text: those are drawn from
    the data. Returns an image id (I#) to place in documents, decks or infographics; the image is also a file."""
    scope = await caller(ctx)
    cid, mid = _ids(ctx)
    s = settings()
    if mid and await repo(ctx).images_for_message(mid) >= s.images_per_turn:
        raise ValueError(f"At most {s.images_per_turn} images per request.")
    try:
        img = await image_gen.generate(prompt, aspect)
    except image_gen.ImageError as e:
        raise ValueError(str(e)) from None
    png = img.png
    if not png.startswith(b"\x89PNG"):        # some models return JPEG / WebP: store PNG consistently
        from PIL import Image
        buf = io.BytesIO()
        Image.open(io.BytesIO(png)).convert("RGB").save(buf, "PNG")
        png = buf.getvalue()
    conv = await repo(ctx).conversation(cid, scope.user_id) if cid else None
    title = title or "Generated image"
    f = Rendered("image", "png", title, safe_filename(title, "png"), "image/png", png,
                 {"prompt": prompt, "model": img.model, "size": img.size, "cost_usd": round(img.cost_usd, 6),
                  "ai_generated": True})
    row = await _save(ctx, scope, cid if conv else "", mid, f)
    n = len(await repo(ctx).images(cid, scope.user_id)) if conv else 1
    obs.annotate({"image.model": img.model, "image.cost_usd": img.cost_usd})
    return {"image_id": f"I{n}", "files": [row], "created": [_describe(row)],
            "note": f"Use image_id I{n} in an image block or as an infographic illustration."}


def main() -> None:
    serve(mcp, settings().mcp_outputs_port)


if __name__ == "__main__":
    main()
