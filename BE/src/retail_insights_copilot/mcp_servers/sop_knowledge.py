"""MCP server: sop-knowledge. Retrieval over the client's SOPs (pgvector + full-text, RLS by persona).

Tools:
  list_sops        SOP documents the caller may read, with their sections
  search_sops      hybrid semantic + keyword search; returns the best-matching sections
  get_sop_section  the full text of one section (e.g. SOP-SM-001 Section 5.4), including subsections

Run:  uv run python -m retail_insights_copilot.mcp_servers.sop_knowledge     (http://127.0.0.1:8102/mcp)
"""

from __future__ import annotations

import re

import numpy as np

from retail_insights_copilot.llm import aembed
from retail_insights_copilot.mcp_servers.common import (Context, caller, new_server, pools, scoped_query, serve,
                                                        settings)

mcp = new_server(
    "sop-knowledge",
    instructions="Cascade Ridge Outfitters standard operating procedures (org standards, thresholds, "
                 "required actions, escalation rules). Search first, then quote and cite sections.",
    vector=True,
)

HYBRID_SQL = """
WITH q AS (
  SELECT %(emb)s::vector AS e,
         NULLIF(replace(plainto_tsquery('english', %(text)s)::text, ' & ', ' | '), '')::tsquery AS t
),
sem AS (
  SELECT c.chunk_id, row_number() OVER (ORDER BY c.embedding <=> q.e) AS r, 1 - (c.embedding <=> q.e) AS similarity
  FROM sop_chunks c, q ORDER BY c.embedding <=> q.e LIMIT 20
),
kw AS (
  SELECT c.chunk_id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q.t) DESC) AS r
  FROM sop_chunks c, q WHERE q.t IS NOT NULL AND c.tsv @@ q.t
  ORDER BY ts_rank_cd(c.tsv, q.t) DESC LIMIT 20
)
SELECT c.chunk_id, c.sop_id, d.title AS sop_title, d.version, c.section_number, c.section_title,
       c.heading_path, c.content,
       round((COALESCE(1.0 / (60 + sem.r), 0) + COALESCE(1.0 / (60 + kw.r), 0))::numeric, 5) AS score,
       round(sem.similarity::numeric, 3) AS similarity
FROM sop_chunks c
JOIN sop_documents d USING (sop_id)
LEFT JOIN sem USING (chunk_id)
LEFT JOIN kw USING (chunk_id)
WHERE sem.chunk_id IS NOT NULL OR kw.chunk_id IS NOT NULL
ORDER BY score DESC
LIMIT %(k)s
"""


def _cite(r: dict) -> dict:
    sec = f" Section {r['section_number']}" if r.get("section_number") else ""
    return {"kind": "sop", "sop_id": r["sop_id"], "section": r.get("section_number"),
            "title": f"{r['sop_id']}{sec} {r['section_title']}", "heading_path": r["heading_path"],
            "sop_title": r["sop_title"], "version": r.get("version"),
            "excerpt": " ".join(r["content"].replace("#", "").split())[:280]}


@mcp.tool(title="SOP list")
async def list_sops(ctx: Context) -> dict:
    """List the SOP documents available to the caller: id, title, version, effective date, who it applies
    to, related KPIs, and the section outline."""
    scope = await caller(ctx)
    _, docs, _ = await scoped_query(pools(ctx).agent, scope, """
        SELECT d.sop_id, d.title, d.version, d.effective_date, d.owner, d.applies_to, d.related_kpis,
               (SELECT json_agg(json_build_object('section', c.section_number, 'title', c.section_title)
                                ORDER BY c.chunk_order)
                FROM sop_chunks c WHERE c.sop_id = d.sop_id) AS sections
        FROM sop_documents d ORDER BY d.sop_id""")
    return {"persona": scope.persona, "documents": docs}


@mcp.tool(title="SOP search")
async def search_sops(ctx: Context, query: str, top_k: int = 5) -> dict:
    """Find the SOP sections most relevant to a question (semantic + keyword hybrid search).
    Returns section text with ids you can cite, e.g. "SOP-SM-001 Section 5.4".

    Args:
        query: A natural-language question or topic, e.g. "what to do when a vendor delay causes out of stocks".
        top_k: Number of sections to return (1-8).
    """
    scope = await caller(ctx)
    top_k = max(1, min(int(top_k), 8))
    emb = np.array((await aembed([query]))[0], dtype=np.float32)
    _, rows, _ = await scoped_query(pools(ctx).agent, scope, HYBRID_SQL, {"emb": emb, "text": query, "k": top_k})
    return {"query": query,
            "results": [{**{k: r[k] for k in ("sop_id", "sop_title", "section_number", "section_title",
                                               "heading_path", "content", "score", "similarity")},
                         "citation": _cite(r)} for r in rows]}


@mcp.tool(title="SOP section")
async def get_sop_section(ctx: Context, sop_id: str, section: str) -> dict:
    """Get the full text of one SOP section, including its subsections (e.g. section "5" returns 5.1-5.5).

    Args:
        sop_id: e.g. "SOP-SM-001".
        section: section number, e.g. "5.4" or "4".
    """
    scope = await caller(ctx)
    section = re.sub(r"^(section|sec\.?|§)\s*", "", section.strip(), flags=re.I).rstrip(".")
    _, rows, _ = await scoped_query(pools(ctx).agent, scope, """
        SELECT c.sop_id, d.title AS sop_title, d.version, c.section_number, c.section_title, c.heading_path, c.content
        FROM sop_chunks c JOIN sop_documents d USING (sop_id)
        WHERE upper(c.sop_id) = upper(%(sop)s)
          AND (c.section_number = %(sec)s OR c.section_number LIKE %(sec)s || '.%%')
        ORDER BY c.chunk_order""", {"sop": sop_id.strip(), "sec": section})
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
