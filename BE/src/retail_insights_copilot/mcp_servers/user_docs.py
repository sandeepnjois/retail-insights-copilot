"""MCP server: user-docs. The files the user attached to the current chat (ad-hoc analysis).

Tools:
  list_documents    the chat's files: kind, pages, summary, outline, and spreadsheet tables (columns, rows)
  search_documents  hybrid semantic + keyword search over the files' text (pgvector + full-text, RRF)
  read_document     the full text of a page range / consecutive parts of one file
  query_tables      ONE DuckDB SELECT over the spreadsheet tables (sandboxed; see uploads/tables.py)

Scope: the user and the conversation come from the trusted headers set by the API (X-User-Id,
X-Conversation-Id), never from the LLM. Only files that user attached to that conversation are
visible, so one chat can't read another chat's files.

Run:  uv run python -m retail_insights_copilot.mcp_servers.user_docs     (http://127.0.0.1:8103/mcp)
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid

from retail_insights_copilot.llm import aembed
from retail_insights_copilot.mcp_servers.common import (Context, caller, new_server, pools, result_title, serve,
                                                       settings)
from retail_insights_copilot.security.scope import HDR_CONV
from retail_insights_copilot.security.sql_guard import SqlRejected
from retail_insights_copilot.uploads import storage
from retail_insights_copilot.uploads.repository import vector_literal
from retail_insights_copilot.uploads.tables import check_duckdb_sql, run_query

mcp = new_server(
    "user-docs",
    instructions="Files the user uploaded to this chat (PDF, slides, Word, spreadsheets, text). List them, search "
                 "and read the text, and query spreadsheet tables with SQL. Cite what you use.",
)
MAX_READ_CHARS = 14000

DOCS_SQL = """
SELECT u.upload_id::text, u.filename, u.doc_kind, u.page_count, u.chunk_count, u.tables, u.summary, u.metadata,
       cu.attached_at
FROM app.conversation_uploads cu
JOIN app.conversations c USING (conversation_id)
JOIN app.user_uploads u USING (upload_id)
WHERE cu.conversation_id = %s AND c.user_id = %s AND u.user_id = %s AND u.status = 'ready'
ORDER BY cu.attached_at, u.filename"""

SEARCH_SQL = """
WITH q AS (
  SELECT %(emb)s::vector AS e,
         NULLIF(replace(plainto_tsquery('english', %(text)s)::text, ' & ', ' | '), '')::tsquery AS t
),
c AS (SELECT * FROM app.upload_chunks WHERE upload_id = ANY(%(ids)s::uuid[])),
sem AS (
  SELECT c.upload_id, c.chunk_no, row_number() OVER (ORDER BY c.embedding <=> q.e) AS r,
         1 - (c.embedding <=> q.e) AS similarity
  FROM c, q WHERE c.embedding IS NOT NULL ORDER BY c.embedding <=> q.e LIMIT 30
),
kw AS (
  SELECT c.upload_id, c.chunk_no, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q.t) DESC) AS r
  FROM c, q WHERE q.t IS NOT NULL AND c.tsv @@ q.t ORDER BY ts_rank_cd(c.tsv, q.t) DESC LIMIT 30
)
SELECT c.upload_id::text, c.chunk_no, c.location, c.page_number, c.heading, c.content,
       round((COALESCE(1.0 / (60 + sem.r), 0) + COALESCE(1.0 / (60 + kw.r), 0))::numeric, 5) AS score,
       round(sem.similarity::numeric, 3) AS similarity
FROM c LEFT JOIN sem USING (upload_id, chunk_no) LEFT JOIN kw USING (upload_id, chunk_no)
WHERE sem.chunk_no IS NOT NULL OR kw.chunk_no IS NOT NULL
ORDER BY score DESC LIMIT %(k)s"""


async def _session(ctx: Context) -> list[dict]:
    """The ready files attached to the caller's conversation, with SQL table names unique across them."""
    scope = await caller(ctx)
    cid = ctx.request_context.request.headers.get(HDR_CONV, "")
    try:
        uuid.UUID(cid)
    except ValueError as e:
        raise PermissionError("Missing conversation context. Calls must come through the copilot API.") from e
    async with pools(ctx).meta.connection() as conn:
        docs = [dict(r) for r in await (await conn.execute(DOCS_SQL, (cid, scope.user_id, scope.user_id))).fetchall()]
    seen: set[str] = set()
    for d in docs:
        for t in d["tables"]:
            name, n = t["name"], 2
            while name in seen:
                name, n = f"{t['name']}_{n}", n + 1
            seen.add(name)
            t["sql_name"] = name
    return docs


def _resolve(docs: list[dict], ref: str) -> dict:
    ref = (ref or "").strip().strip("\"'")
    if not docs:
        raise ValueError("No files are attached to this chat.")
    for d in docs:
        if ref in (d["upload_id"], d["filename"]) or ref.lower() == d["filename"].lower():
            return d
    hits = [d for d in docs if ref and ref.lower() in d["filename"].lower()]
    if len(hits) == 1:
        return hits[0]
    raise ValueError(f"Unknown document {ref!r}. Use one of: {', '.join(d['filename'] for d in docs)}.")


def _excerpt(text: str, n: int = 280) -> str:
    text = re.sub(r"^\s*\|?(\s*:?-{3,}:?\s*\|)+\s*$", "", text, flags=re.M)      # markdown table separator rows
    return " ".join(text.replace("#", "").replace("|", " ").split())[:n]


def _cite(d: dict, location: str, text: str, page: int | None = None) -> dict:
    return {"kind": "doc", "upload_id": d["upload_id"], "filename": d["filename"], "doc_kind": d["doc_kind"],
            "location": location, "page": page, "title": f"{d['filename']} · {location}", "excerpt": _excerpt(text)}


@mcp.tool(title="Your files")
async def list_documents(ctx: Context) -> dict:
    """List the files attached to this chat: name, kind, pages/slides/sheets, a short summary, an outline of
    their parts, and for spreadsheets the SQL tables (name, columns with types, row count) for query_tables."""
    docs = await _session(ctx)
    async with pools(ctx).meta.connection() as conn:
        outline = await (await conn.execute("""
            SELECT upload_id::text, json_agg(json_build_object('part', chunk_no, 'location', location,
                   'heading', left(heading, 80)) ORDER BY chunk_no) AS parts
            FROM app.upload_chunks WHERE upload_id = ANY(%s::uuid[]) GROUP BY upload_id""",
            ([d["upload_id"] for d in docs],))).fetchall()
    parts = {r["upload_id"]: r["parts"] for r in outline}
    return {"documents": [{
        "document": d["filename"], "upload_id": d["upload_id"], "kind": d["doc_kind"],
        "pages": d["page_count"], "parts": d["chunk_count"], "summary": d["summary"],
        "warnings": (d["metadata"] or {}).get("warnings", []),
        "outline": parts.get(d["upload_id"], [])[:80],
        "tables": [{"table": t["sql_name"], "sheet": t["sheet"], "row_count": t["row_count"], "columns": t["columns"]}
                   for t in d["tables"]],
    } for d in docs], "sql_dialect": "DuckDB"}


@mcp.tool(title="File search")
async def search_documents(ctx: Context, query: str, top_k: int = 6, document: str | None = None) -> dict:
    """Find the passages of the attached files most relevant to a question (semantic + keyword search).
    Returns passage text with its location (page / slide / section / sheet) and ids you can cite.

    Args:
        query: A natural-language question or topic, e.g. "vendor delivery delays in September".
        top_k: Number of passages to return (1-10).
        document: Optional file name (or upload_id) to search only that file.
    """
    docs = await _session(ctx)
    if not docs:
        raise ValueError("No files are attached to this chat.")
    pick = [_resolve(docs, document)] if document else docs
    by_id = {d["upload_id"]: d for d in pick}
    emb = (await aembed([query]))[0]
    async with pools(ctx).meta.connection() as conn:
        rows = await (await conn.execute(SEARCH_SQL, {"emb": vector_literal(emb), "text": query,
                                                      "ids": list(by_id), "k": max(1, min(int(top_k), 10))})).fetchall()
    return {"query": query, "results": [{
        "document": by_id[r["upload_id"]]["filename"], "part": r["chunk_no"], "location": r["location"],
        "heading": r["heading"], "content": r["content"], "score": float(r["score"]),
        "similarity": float(r["similarity"]) if r["similarity"] is not None else None,
        "citation": _cite(by_id[r["upload_id"]], r["location"], r["content"], r["page_number"]),
    } for r in rows]}


@mcp.tool(title="File read")
async def read_document(ctx: Context, document: str, page_from: int | None = None, page_to: int | None = None,
                        start_part: int = 1) -> dict:
    """Read the full text of one attached file, in order. For PDFs and slides give a page / slide range
    (page_from..page_to). Otherwise it reads consecutive parts from start_part (parts are listed in the
    outline of list_documents and returned by search_documents). Long reads are cut; continue from next_part.

    Args:
        document: File name (or upload_id).
        page_from: First page / slide number (PDF, PowerPoint).
        page_to: Last page / slide number (defaults to page_from + 4).
        start_part: First part number to read when no page range is given.
    """
    d = _resolve(await _session(ctx), document)
    async with pools(ctx).meta.connection() as conn:
        if page_from is not None:
            page_to = page_to if page_to is not None else page_from + 4
            rows = await (await conn.execute("""
                SELECT chunk_no, location, page_number, content FROM app.upload_chunks
                WHERE upload_id = %s AND page_number BETWEEN %s AND %s ORDER BY chunk_no""",
                (d["upload_id"], page_from, page_to))).fetchall()
        else:
            rows = await (await conn.execute("""
                SELECT chunk_no, location, page_number, content FROM app.upload_chunks
                WHERE upload_id = %s AND chunk_no >= %s ORDER BY chunk_no LIMIT 40""",
                (d["upload_id"], max(1, int(start_part))))).fetchall()
    if not rows:
        raise ValueError(f"Nothing at that position in {d['filename']} (it has {d['page_count']} pages/sections and "
                         f"{d['chunk_count']} parts).")
    out, size = [], 0
    for r in rows:
        if out and size + len(r["content"]) > MAX_READ_CHARS:
            break
        out.append(r)
        size += len(r["content"])
    last = out[-1]
    more = last["chunk_no"] < d["chunk_count"] and (page_from is None or len(out) < len(rows))
    loc = (f"{'slides' if d['doc_kind'] == 'slides' else 'pages'} {out[0]['page_number']}-{last['page_number']}"
           if out[0]["page_number"] is not None and last["page_number"] != out[0]["page_number"]
           else out[0]["location"] if len(out) == 1 else f"{out[0]['location']} - {last['location']}")
    text = "\n\n".join(f"[{r['location']}]\n{r['content']}" for r in out)
    return {"document": d["filename"], "location": loc, "content": text,
            "next_part": last["chunk_no"] + 1 if more else None,
            "citation": _cite(d, re.sub(r" \(part \d+\)", "", loc), out[0]["content"], out[0]["page_number"])}


@mcp.tool(title="File query")
async def query_tables(ctx: Context, sql: str, purpose: str) -> dict:
    """Run ONE read-only DuckDB SELECT over the spreadsheet tables of the attached files and return the rows.
    Use the exact table and column names from list_documents. Aggregate in SQL; results are capped.
    If the query is rejected or fails, read the error, fix the SQL and try again.

    Args:
        sql: A single SELECT (CTEs allowed) in DuckDB SQL, e.g. SELECT region, sum(sales) FROM q3_sales GROUP BY 1.
        purpose: A short title for the result, written as a noun phrase, e.g. 'Sales by region,
            Q3'. Shown to the user above the data, so not a command
            such as 'Find ...'.
    """
    docs = await _session(ctx)
    tables = {t["sql_name"]: (d, t) for d in docs for t in d["tables"]}
    if not tables:
        raise ValueError("None of the attached files has tabular data. Use search_documents / read_document.")
    try:
        checked = check_duckdb_sql(sql, set(tables))
    except SqlRejected as e:
        raise ValueError(f"Query rejected: {e}") from e
    paths = {name: str(await asyncio.to_thread(storage.cached_path, tables[name][1]["storage_key"]))
             for name in checked.tables}
    t0 = time.perf_counter()
    try:
        cols, rows, truncated = await asyncio.to_thread(run_query, paths, checked.sql, settings().sql_row_limit)
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001 - DuckDB errors go back to the LLM so it can self-correct
        raise ValueError(f"Query failed in DuckDB: {str(e).splitlines()[0][:400]}") from e
    ms = int((time.perf_counter() - t0) * 1000)
    files = sorted({tables[n][0]["filename"] for n in checked.tables})
    return {"columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated,
            "row_limit": settings().sql_row_limit,
            "citation": {"kind": "doc_sql", "title": result_title(purpose), "tables": checked.tables, "files": files,
                         "sql": checked.sql, "row_count": len(rows), "duration_ms": ms}}


def main() -> None:
    serve(mcp, settings().mcp_docs_port)


if __name__ == "__main__":
    main()
