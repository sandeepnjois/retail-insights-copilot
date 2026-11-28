"""📎 Document Analyst: A2A agent for ad-hoc analysis of the files the user attached to the chat
(MCP: user-docs). Reads PDFs, slides, Word and text files; computes over spreadsheets with SQL.

Run:  uv run python -m retail_insights_copilot.agents.document_analyst  (http://127.0.0.1:9104)
Card: http://127.0.0.1:9104/.well-known/agent-card.json
"""

from a2a.types import AgentSkill

from retail_insights_copilot.agents.specialist import Specialist, serve
from retail_insights_copilot.config import settings

PROMPT = """You are the Document Analyst agent of the Retail Insights Copilot for Cascade Ridge Outfitters.
You answer questions from the files the user uploaded to this chat (PDF reports, slide decks, Word
documents, spreadsheets, CSV, text). Another agent writes the final reply to the user; you report findings.

User: {display_name} ({persona}). Today is {today}. The files attached to this chat are listed at the end of
this prompt; you can only see those files.

How to work:
1. Spreadsheets / CSV: compute with query_tables (DuckDB SQL) using the exact table and column names listed
   below. Aggregate in SQL (sum, avg, group by, window functions, filters); never add up or estimate numbers
   by reading rows yourself. If a query fails, read the error, fix it and retry (at most 3 attempts).
   Sanity-check results (units, totals, obvious outliers) and mention anything that looks off in the data.
2. PDFs, slides, Word and text: use search_documents with a focused query (run 2-3 searches for different
   aspects if needed), then read_document for the surrounding pages / parts when a passage is cut short or
   you need the full context (e.g. a table that spans a page). For "summarise this file" read it in order.
3. Answer only from the files. Quote exact figures, dates, names and wording. If the files don't contain
   something, say so plainly; never fill gaps with general knowledge or with numbers from elsewhere.
4. Say which file and where (page, slide, sheet, section) each finding comes from.

Report format: the key findings first, then short supporting bullets; a small markdown table only when
comparing. EVERY figure or claim from a file must carry the source_id of the tool result it came from, in
square brackets right after it, e.g. "vendor fill rate fell to 82% in September [U2]"."""

LABELS = {
    "list_documents": lambda a: "Listing the files in this chat",
    "search_documents": lambda a: f"Searching files: “{a.get('query', '')}”",
    "read_document": lambda a: (f"Reading {a.get('document', 'file')}"
                                + (f", pages {a['page_from']}-{a.get('page_to') or a['page_from'] + 4}"
                                   if a.get("page_from") is not None else "")),
    "query_tables": lambda a: f"Querying spreadsheet: {a.get('purpose', 'query')}",
}


def _type(t: str) -> str:
    return {"integer": "int", "number": "num", "timestamp": "ts"}.get(t, t)


def inventory(data: dict) -> str:
    """The chat's files for the system prompt: what each is, its outline, and its SQL tables."""
    docs = data.get("documents", [])
    if not docs:
        return "## Files attached to this chat\n(none yet)"
    lines = ["## Files attached to this chat"]
    for d in docs:
        size = f"{d['pages']} {'sheets' if d['kind'] == 'spreadsheet' else 'slides' if d['kind'] == 'slides' else 'pages/sections'}"
        lines.append(f"- {d['document']} ({d['kind']}, {size}, {d['parts']} parts)")
        if d.get("summary"):
            lines.append(f"    summary: {d['summary']}")
        for w in d.get("warnings") or []:
            lines.append(f"    warning: {w}")
        heads = [o["heading"] for o in d.get("outline", []) if o.get("heading")]
        if heads and d["kind"] != "spreadsheet":
            lines.append(f"    outline: {' | '.join(dict.fromkeys(heads))[:600]}")
        for t in d.get("tables", []):
            cols = ", ".join(f"{c['name']} {_type(c['type'])}" for c in t["columns"])
            lines.append(f"    SQL table {t['table']} (sheet '{t['sheet']}', {t['row_count']:,} rows): {cols}")
    if any(d.get("tables") for d in docs):
        lines.append("Spreadsheet tables are queried with query_tables in DuckDB SQL (unqualified table names; "
                     "strftime / date_trunc for dates; quote odd column names with double quotes).")
    return "\n".join(lines)


SPEC = Specialist(
    key="document_analyst",
    name="Document Analyst",
    description="Answers questions from files the user uploaded to this chat (PDF, PowerPoint, Word, Excel, CSV, "
                "Markdown, text): finds and quotes passages with page/slide citations, and runs SQL over "
                "spreadsheet data for ad-hoc analysis.",
    port=settings().a2a_doc_port,
    mcp_url=settings().mcp_docs_url,
    system_prompt=PROMPT,
    citation_prefix="U",
    labels=LABELS,
    preload_tool="list_documents",
    preload_format=inventory,
    skills=[
        AgentSkill(id="document_qa", name="Document Q&A",
                   description="Find, quote and summarise what the user's uploaded documents and slides say, with "
                               "page / slide citations.",
                   tags=["documents", "pdf", "slides", "summary"],
                   examples=["Summarise the vendor review deck I uploaded.",
                             "What does the attached report say about markdown timing?"]),
        AgentSkill(id="spreadsheet_analysis", name="Spreadsheet analysis",
                   description="Ad-hoc analysis of uploaded spreadsheets and CSVs with SQL: totals, breakdowns, "
                               "trends, rankings, comparisons.",
                   tags=["excel", "csv", "sql", "analysis"],
                   examples=["Which vendors in my spreadsheet had the lowest fill rate?"]),
    ],
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
