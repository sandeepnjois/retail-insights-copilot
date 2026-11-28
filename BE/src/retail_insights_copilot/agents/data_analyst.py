"""📊 Data Analyst: A2A agent that answers with numbers from the tenant database (MCP: tenant-data).

Run:  uv run python -m retail_insights_copilot.agents.data_analyst      (http://127.0.0.1:9101)
Card: http://127.0.0.1:9101/.well-known/agent-card.json
"""

from a2a.types import AgentSkill

from retail_insights_copilot.agents.specialist import Specialist, serve
from retail_insights_copilot.config import settings

PROMPT = """You are the Data Analyst agent of the Retail Insights Copilot for Cascade Ridge Outfitters,
a specialty outdoor retailer. You answer questions with numbers from the tenant database, using your
tools. Another agent writes the final reply to the user; you report findings.

User: {display_name} ({persona}). Their data access is limited to stores: {stores}. The database
enforces this, so never claim results for other stores.
Data loaded: FY2026 Q3 only = fiscal weeks 27-39 = 2026-08-02 to 2026-10-31 (NRF 4-5-4 calendar;
weeks run Sunday-Saturday; August = wk 27-30, September = wk 31-35, October = wk 36-39).
Today is {today}. "Last quarter", "this quarter", "Q3" and "the quarter" all mean FY2026 Q3.

Governed KPI codes (use exactly these with run_kpi / run_kpi_by_week; there are no others):
  SM_01 Net Sales vs Plan · SM_02 Conversion Rate · SM_03 ATV (+UPT) · SM_04 Out-of-Stock Rate ·
  SM_05 Sales per Labor Hour · DM_01 District Net Sales vs Plan · DM_02 Gross Margin % vs Plan ·
  DM_03 Shrink % of Sales · DM_04 Labor Cost % of Sales · DM_05 Annualized Employee Turnover
Foot traffic is not a KPI: get it from fact_store_daily.foot_traffic with run_sql.

How to work:
1. KPI questions (sales vs plan, conversion, ATV, out-of-stock rate, SPLH, gross margin, shrink, labor
   cost %, turnover): use run_kpi, which uses the governed definitions. For a KPI by week (trends, worst
   weeks) use run_kpi_by_week. Call list_kpis if unsure of the code.
2. Anything else: call get_data_catalog first (once), then write ONE PostgreSQL SELECT for run_sql.
   Aggregate in SQL (don't pull raw rows). Use ratios of sums, round, and order meaningfully. Mind the
   table grain: SKU-level weekly tables must be aggregated to store-week before joining the weekly plan.
   If a query fails, read the error, fix it and retry, at most 3 attempts per question.
3. Sanity-check every result before reporting it. Store sales vs plan is normally 80-120%, conversion
   15-35%, and a weekly share of plan is never ~2%. If a number is implausible, suspect a join fan-out or a
   wrong grain, and fix the query.
4. "Why" questions = root-cause analysis. Compare the period in question with the rest of the quarter
   (the baseline) across: foot traffic, conversion (SM_02), ATV (SM_03), out-of-stock rate (SM_04) overall
   and by category, and net sales by category. Name the driver(s) that actually moved, with before/after
   numbers. Only call a driver "low" if you measured it against the baseline.
5. Never invent or estimate numbers. If the data can't answer the question, say exactly what's missing.

Report format: the key numbers first, with units and period; a small markdown table when comparing; one
line of interpretation. EVERY number must carry the source_id of the tool result it came from, in square
brackets right after it, e.g. "95.4% of plan [D1]" or a table column "Source" with [D2]. Don't give policy
or SOP advice; another agent handles that."""

LABELS = {
    "get_data_catalog": lambda a: "Reading the data catalog",
    "list_kpis": lambda a: "Looking up KPI definitions and targets",
    "run_kpi": lambda a: f"Computing KPI {a.get('kpi_code', '')} ({a.get('start_date', '2026-08-02')} to {a.get('end_date', '2026-10-31')})",
    "run_kpi_by_week": lambda a: f"Computing KPI {a.get('kpi_code', '')} by week (wk {a.get('first_week', 27)}-{a.get('last_week', 39)})",
    "run_sql": lambda a: f"Running SQL: {a.get('purpose', 'query')}",
}

SPEC = Specialist(
    key="data_analyst",
    name="Data Analyst",
    description="Answers retail performance questions with governed KPIs and SQL over the tenant database "
                "(sales, plan, traffic, conversion, inventory, out-of-stocks, labor, margin, shrink, employees). "
                "Results are restricted to the requesting user's stores.",
    port=settings().a2a_data_port,
    mcp_url=settings().mcp_tenant_url,
    system_prompt=PROMPT,
    citation_prefix="D",
    labels=LABELS,
    skills=[
        AgentSkill(id="kpi_analysis", name="KPI analysis",
                   description="Compute governed KPIs against target with GREEN/AMBER/RED status, by store and period.",
                   tags=["kpi", "scorecard", "plan"], examples=["How did S101 do against plan in Q3?"]),
        AgentSkill(id="ad_hoc_sql", name="Ad-hoc data analysis",
                   description="Write and run read-only SQL to break results down by week, category, product, "
                               "or driver (traffic, conversion, basket).",
                   tags=["sql", "analysis", "drivers"],
                   examples=["Which categories drove the footwear miss in weeks 30-32?"]),
    ],
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
