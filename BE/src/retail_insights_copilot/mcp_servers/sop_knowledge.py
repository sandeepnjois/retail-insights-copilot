"""MCP server: sop-knowledge. Retrieval over the client's SOPs, limited to what the caller's persona may read.

Tools:
  list_sops        SOP documents the caller may read, with their sections
  search_sops      hybrid semantic + keyword search; returns the best-matching sections
  get_sop_section  the full text of one section (e.g. SOP-SM-001 Section 5.4), including subsections

The documents live in the knowledge base (ports/knowledge.py; `knowledge_base:` in config/infrastructure.yaml):
pgvector + Postgres full-text today. This server embeds the query, asks the port, and shapes results and citations.

Run:  uv run python -m retail_insights_copilot.mcp_servers.sop_knowledge     (http://127.0.0.1:8102/mcp)
"""

from __future__ import annotations

import re
from dataclasses import asdict

from retail_insights_copilot.llm import aembed
from retail_insights_copilot.mcp_servers.common import Context, caller, infra, jsonable, new_server, serve, settings
from retail_insights_copilot.ports.knowledge import Passage

mcp = new_server(
    "sop-knowledge",
    instructions="Cascade Ridge Outfitters standard operating procedures (org standards, thresholds, "
                 "required actions, escalation rules). Search first, then quote and cite sections.",
)


def _row(p: Passage) -> dict:
    """A passage in this server's (and the agent's) vocabulary."""
    return {"sop_id": p.doc_id, "sop_title": p.doc_title, "version": p.version, "section_number": p.section,
            "section_title": p.section_title, "heading_path": p.heading_path, "content": p.content,
            "score": p.score, "similarity": p.similarity}


def _cite(r: dict) -> dict:
    sec = f" Section {r['section_number']}" if r.get("section_number") else ""
    return {"kind": "sop", "sop_id": r["sop_id"], "section": r.get("section_number"),
            "title": f"{r['sop_id']}{sec} {r['section_title']}", "heading_path": r["heading_path"],
            "sop_title": r["sop_title"], "version": r.get("version"),
            "excerpt": " ".join(r["content"].replace("#", "").split())[:280]}


@mcp.tool()
async def list_sops(ctx: Context) -> dict:
    """List the SOP documents available to the caller: id, title, version, effective date, who it applies
    to, related KPIs, and the section outline."""
    scope = await caller(ctx)
    docs = await infra().knowledge.documents(scope)
    return {"persona": scope.persona,
            "documents": [jsonable({"sop_id": d.doc_id, **{k: v for k, v in asdict(d).items() if k != "doc_id"}})
                          for d in docs]}


@mcp.tool()
async def search_sops(ctx: Context, query: str, top_k: int = 5) -> dict:
    """Find the SOP sections most relevant to a question (semantic + keyword hybrid search).
    Returns section text with ids you can cite, e.g. "SOP-SM-001 Section 5.4".

    Args:
        query: A natural-language question or topic, e.g. "what to do when a vendor delay causes out of stocks".
        top_k: Number of sections to return (1-8).
    """
    scope = await caller(ctx)
    top_k = max(1, min(int(top_k), 8))
    [vector] = await aembed([query])
    rows = [_row(p) for p in await infra().knowledge.search(scope, query, vector, top_k)]
    return {"query": query,
            "results": [{**{k: r[k] for k in ("sop_id", "sop_title", "section_number", "section_title",
                                               "heading_path", "content", "score", "similarity")},
                         "citation": _cite(r)} for r in rows]}


@mcp.tool()
async def get_sop_section(ctx: Context, sop_id: str, section: str) -> dict:
    """Get the full text of one SOP section, including its subsections (e.g. section "5" returns 5.1-5.5).

    Args:
        sop_id: e.g. "SOP-SM-001".
        section: section number, e.g. "5.4" or "4".
    """
    scope = await caller(ctx)
    section = re.sub(r"^(section|sec\.?|§)\s*", "", section.strip(), flags=re.I).rstrip(".")
    rows = [_row(p) for p in await infra().knowledge.section(scope, sop_id, section)]
    if not rows:
        raise ValueError(f"No section {section} in {sop_id} (or you don't have access). Call list_sops for the outline.")
    return {"sop_id": rows[0]["sop_id"], "sop_title": rows[0]["sop_title"], "section": section,
            "content": "\n\n".join(r["content"] for r in rows),
            "citation": _cite({**rows[0], "section_number": section,
                               "section_title": rows[0]["section_title"] if len(rows) == 1 else rows[0]["heading_path"].split(" › ")[1]})}


def main() -> None:
    serve(mcp, settings().mcp_sop_port)


if __name__ == "__main__":
    main()
