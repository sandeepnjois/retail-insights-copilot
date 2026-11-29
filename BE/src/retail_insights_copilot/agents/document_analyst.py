"""📎 Document Analyst: A2A agent for ad-hoc analysis of the files the user attached to the chat
(MCP: user-docs). Reads PDFs, slides, Word and text files; computes over spreadsheets with SQL.

Prompt: `<namespace>.document_analyst` in the MLflow Prompt Registry; the chat's file inventory is preloaded
through list_documents and passed in as {{preloaded_context}}.

Run:  uv run python -m retail_insights_copilot.agents.document_analyst  (http://127.0.0.1:9104)
Card: http://127.0.0.1:9104/.well-known/agent-card.json
"""

from retail_insights_copilot.agents.specialist import Specialist, serve
from retail_insights_copilot.config import settings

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
    name="Document Analyst",      # card name, description and skills: use-case profile (agents.document_analyst.card)
    description="Answers questions from files the user uploaded to this chat (PDF, PowerPoint, Word, Excel, CSV, "
                "Markdown, text): quotes passages with page/slide citations and runs SQL over spreadsheet data.",
    port=settings().a2a_doc_port,
    mcp_url=settings().mcp_docs_url,
    prompt_name="document_analyst",
    citation_prefix="U",
    labels=LABELS,
    preload_tool="list_documents",
    preload_format=inventory,
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
