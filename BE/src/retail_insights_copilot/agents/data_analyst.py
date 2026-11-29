"""📊 Data Analyst: A2A agent that answers with numbers from the tenant database (MCP: tenant-data).

Prompt: `<namespace>.data_analyst` in the MLflow Prompt Registry (generic; the domain notes, KPI catalog,
sanity ranges and root-cause method arrive as variables from the use-case profile and session context).
The database schema is preloaded through get_data_catalog and passed in as {{preloaded_context}}.

Run:  uv run python -m retail_insights_copilot.agents.data_analyst      (http://127.0.0.1:9101)
Card: http://127.0.0.1:9101/.well-known/agent-card.json
"""

from retail_insights_copilot.agents.specialist import Specialist, serve
from retail_insights_copilot.config import settings

LABELS = {
    "get_data_catalog": lambda a: "Reading the data catalog",
    "list_kpis": lambda a: "Looking up KPI definitions and targets",
    "run_kpi": lambda a: f"Computing KPI {a.get('kpi_code', '')}" + (
        f" ({a.get('start_date', '…')} to {a.get('end_date', '…')})" if a.get("start_date") or a.get("end_date") else ""),
    "run_kpi_by_week": lambda a: f"Computing KPI {a.get('kpi_code', '')} by week" + (
        f" (wk {a.get('first_week', '…')}-{a.get('last_week', '…')})" if a.get("first_week") or a.get("last_week") else ""),
    "run_sql": lambda a: f"Running SQL: {a.get('purpose', 'query')}",
}

def _short_type(t: str) -> str:
    return ("int" if "int" in t else "num" if "numeric" in t or "double" in t else "date" if t == "date"
            else "bool" if "bool" in t else "text")


def schema_brief(catalog: dict) -> str:
    """Compact schema for the system prompt: tables, grain, columns + types, keys and SQL guidance."""
    lines = ["## Database schema (PostgreSQL; unqualified table names; RLS limits rows to the user's stores)"]
    for t in catalog.get("tables", []):
        desc = (t.get("description") or "").split(". ")[0]
        cols = ", ".join(f"{c['name']} {_short_type(c['type'])}" for c in t["columns"])
        lines.append(f"- {t['name']}: {desc}.\n    columns: {cols}")
        if t.get("primary_key"):
            lines.append(f"    {t['primary_key']}")
    lines.append("## SQL guidance")
    lines += [f"- {g}" for g in catalog.get("guidance", [])]
    p = catalog.get("data_period", {})
    lines.append(f"- Data period: {p.get('start_date')} to {p.get('end_date')} ({p.get('calendar', '')})")
    return "\n".join(lines)


SPEC = Specialist(
    key="data_analyst",
    name="Data Analyst",          # card name, description and skills: use-case profile (agents.data_analyst.card)
    description="Answers questions with governed KPIs and read-only SQL over the organisation's database, "
                "restricted to the requesting user's data access.",
    port=settings().a2a_data_port,
    mcp_url=settings().mcp_tenant_url,
    prompt_name="data_analyst",
    citation_prefix="D",
    labels=LABELS,
    preload_tool="get_data_catalog",
    preload_format=schema_brief,
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
