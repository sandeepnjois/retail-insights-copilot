"""MCP server: tenant-data. Governed, row-level-secured access to the client's operational data.

Tools (the LLM chooses among them):
  get_data_catalog  tables, columns, keys and business descriptions (from Postgres COMMENTs)
  list_kpis         the caller's KPIs with definitions and targets
  run_kpi           compute a governed KPI (SQL from app.kpi_definitions) for a date range
  run_kpi_by_week   the same governed KPI, per fiscal week (trends, best/worst weeks)
  run_sql           run one read-only SELECT written by the agent (guarded + RLS)
  search_verified_queries  approved, known-good queries that answer a question like this one
  run_verified_query       run one of them with typed parameter values (guarded + RLS, like run_sql)

Every result carries a `citation` describing exactly what data produced it.

Run:  uv run python -m retail_insights_copilot.mcp_servers.tenant_data     (http://127.0.0.1:8101/mcp)
"""

from __future__ import annotations

import time
import uuid
from datetime import date, timedelta
from typing import Any

from retail_insights_copilot.kpis import kpis_named, to_psycopg
from retail_insights_copilot.llm import aembed
from retail_insights_copilot.mcp_servers.common import (Context, caller, column_units, jsonable, new_server, pools,
                                                        result_title, scoped_query, serve, settings)
from retail_insights_copilot.prompts.usecase import usecase
from retail_insights_copilot.security.sql_guard import SqlRejected, check_sql
from retail_insights_copilot.verified.repository import VerifiedQueryRepository
from retail_insights_copilot.verified.template import (TemplateError, describe_params, parse_params, render,
                                                       resolve_values)

DATA_PERIOD = {"fiscal_year": 2026, "quarter": 3, "fiscal_weeks": "27-39",
               "start_date": "2026-08-02", "end_date": "2026-10-31",
               "calendar": "NRF 4-5-4; weeks run Sunday-Saturday. August = wk 27-30, September = wk 31-35, "
                           "October = wk 36-39."}

mcp = new_server(
    "tenant-data",
    instructions="Read-only access to Cascade Ridge Outfitters' retail operational data (sales, traffic, "
                 "inventory, labor, plan, employees) for the stores the caller may see. Prefer run_kpi for "
                 "governed KPIs; check search_verified_queries before writing SQL; use get_data_catalog before "
                 "writing SQL for run_sql.",
)

_catalog_cache: dict | None = None


async def _catalog(ctx: Context) -> dict:
    global _catalog_cache
    if _catalog_cache:
        return _catalog_cache
    async with pools(ctx).meta.connection() as conn:
        tables = await (await conn.execute("""
            SELECT c.relname AS name, obj_description(c.oid, 'pg_class') AS description,
                   c.relrowsecurity AS store_scoped
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'tenant' AND c.relkind = 'r' AND c.relname NOT LIKE 'sop\\_%%'
            ORDER BY c.relname""")).fetchall()
        cols = await (await conn.execute("""
            SELECT c.relname AS table_name, a.attname AS name, format_type(a.atttypid, a.atttypmod) AS type,
                   col_description(c.oid, a.attnum) AS description, a.attnotnull AS not_null
            FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'tenant' AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY c.relname, a.attnum""")).fetchall()
        keys = await (await conn.execute("""
            SELECT rel.relname AS table_name, con.contype AS kind, pg_get_constraintdef(con.oid) AS definition
            FROM pg_constraint con JOIN pg_class rel ON rel.oid = con.conrelid
            JOIN pg_namespace n ON n.oid = rel.relnamespace
            WHERE n.nspname = 'tenant' AND con.contype IN ('p', 'f')""")).fetchall()
    by_table: dict[str, dict] = {t["name"]: {**t, "columns": [], "primary_key": None, "foreign_keys": []}
                                 for t in tables}
    for c in cols:
        if c["table_name"] in by_table:
            col = {"name": c["name"], "type": c["type"]}
            if c["description"]:
                col["description"] = c["description"]
            by_table[c["table_name"]]["columns"].append(col)
    for k in keys:
        if k["table_name"] in by_table:
            t = by_table[k["table_name"]]
            if k["kind"] == "p":
                t["primary_key"] = k["definition"]
            else:
                t["foreign_keys"].append(k["definition"])
    _catalog_cache = {
        "schema": "tenant",
        "dialect": "PostgreSQL 17",
        "data_period": DATA_PERIOD,
        "tables": list(by_table.values()),
        "guidance": [
            "Tables with store_scoped=true are filtered to the caller's stores automatically (row-level security).",
            "GRAIN: fact_store_daily = 1 row per store per day (store totals). fact_sales_weekly and "
            "fact_inventory_weekly = 1 row per store per SKU per week (40 SKUs). fact_sales_plan = 1 row per store "
            "per week.",
            "FAN-OUT TRAP: never join fact_sales_weekly / fact_inventory_weekly directly to fact_sales_plan (the plan "
            "would be summed 40 times). Aggregate actuals to (store_id, fiscal_week) in a CTE first, or use "
            "fact_store_daily for store totals.",
            "For a KPI by week, prefer the run_kpi_by_week tool over hand-written SQL.",
            "Months are fiscal (4-5-4): August = fiscal_week 27-30, September = 31-35, October = 36-39. Filter by "
            "fiscal_week (or fact_store_daily.fiscal_month), never by calendar dates.",
            "Top-N and bottom-N in one query: use ROW_NUMBER() OVER (...) in a CTE; if you use UNION, wrap each "
            "SELECT that has ORDER BY/LIMIT in parentheses.",
            "Ratios must be ratio-of-sums, e.g. SUM(transaction_count)::numeric / SUM(foot_traffic).",
            "Out-of-stock rate = SUM(days_out_of_stock) / (COUNT(*) * 7) on fact_inventory_weekly.",
        ],
    }
    return _catalog_cache


async def _allowed_tables(ctx: Context) -> set[str]:
    return {t["name"] for t in (await _catalog(ctx))["tables"]}


@mcp.tool(title="Data catalog")
async def get_data_catalog(ctx: Context) -> dict:
    """Describe the tenant database: every table and column with its business meaning, keys and
    join paths, the data period and SQL guidance. Call this before writing SQL for run_sql."""
    await caller(ctx)
    return await _catalog(ctx)


@mcp.tool(title="KPI list")
async def list_kpis(ctx: Context) -> dict:
    """List the caller's KPIs: code, name, definition, formula, unit, direction (higher/lower is better),
    targets per store and related SOPs. Use the code with run_kpi."""
    scope = await caller(ctx)
    async with pools(ctx).meta.connection() as conn:
        rows = await (await conn.execute("""
            SELECT d.kpi_code, d.kpi_name, d.description, d.formula, d.unit, d.direction, d.grain,
                   d.sop_refs, v.kpi_role, v.store_id, v.green_threshold, v.red_threshold, v.display_order
            FROM app.v_user_kpi_targets v JOIN app.kpi_definitions d USING (kpi_id)
            WHERE v.user_id = %s AND v.persona_code = %s
            ORDER BY v.display_order, v.store_id""", (scope.user_id, scope.persona))).fetchall()
        others = await (await conn.execute("""
            SELECT kpi_code, kpi_name FROM app.kpi_definitions
            WHERE is_active AND kpi_code <> ALL(%s) ORDER BY kpi_code""",
            ([r["kpi_code"] for r in rows],))).fetchall()
    kpis: dict[str, dict] = {}
    for r in rows:
        k = kpis.setdefault(r["kpi_code"], {
            "kpi_code": r["kpi_code"], "name": r["kpi_name"], "role": r["kpi_role"],
            "description": r["description"], "formula": r["formula"], "unit": r["unit"],
            "direction": r["direction"], "grain": r["grain"], "sop_refs": r["sop_refs"], "targets": {}})
        k["targets"][r["store_id"]] = {"green": jsonable(r["green_threshold"]), "red": jsonable(r["red_threshold"])}
    return {"persona": scope.persona, "stores": list(scope.stores), "kpis": list(kpis.values()),
            "other_kpis_available": [dict(o) for o in others],
            "status_rule": "higher_is_better: >= green is GREEN, < red is RED, else AMBER; "
                           "lower_is_better: <= green is GREEN, > red is RED, else AMBER."}


def week_dates(first_week: int, last_week: int) -> tuple[date, date]:
    """Fiscal weeks -> (first day, last day), from the use case's fiscal calendar (calendar.fiscal_year_start)."""
    fy = usecase().fiscal_year_start
    if fy is None:
        raise ValueError("This data has no fiscal calendar configured; pass start_date and end_date instead.")
    if not 1 <= first_week <= last_week <= 53:
        raise ValueError("Weeks must satisfy 1 <= first_week <= last_week <= 53.")
    return fy + timedelta(days=(first_week - 1) * 7), fy + timedelta(days=last_week * 7 - 1)


async def _targets(conn, kpi_id, stores: list[str]) -> dict:
    """The target bands a KPI's status is judged against, per unit of the caller's scope (plus the default used for
    the roll-up), so an answer can say *why* a value is GREEN / AMBER / RED, not just that it is."""
    rows = await (await conn.execute(
        "SELECT store_id, green_threshold, red_threshold FROM app.kpi_thresholds WHERE kpi_id = %s", (kpi_id,))).fetchall()
    by = {r["store_id"]: r for r in rows}
    out = {}
    for key in [*stores, None]:
        t = by.get(key) or by.get(None)
        if t:
            out[key or "rollup"] = {"green": jsonable(t["green_threshold"]), "red": jsonable(t["red_threshold"])}
    return out


@mcp.tool(title="KPI")
async def run_kpi(ctx: Context, kpi_code: str, start_date: date | None = None, end_date: date | None = None,
                  first_week: int | None = None, last_week: int | None = None) -> dict:
    """Compute a governed KPI per unit of the caller's scope (plus the roll-up across all of it) for a period, with
    GREEN/AMBER/RED status, the target bands behind the status, and the components the KPI is computed from.

    Give the period EITHER as fiscal weeks (first_week/last_week, preferred for fiscal months, quarters and weeks:
    the dates are worked out for you) OR as dates (start_date/end_date). Weekly KPIs include whole fiscal weeks
    inside the range. Default: the whole data period.

    Args:
        kpi_code: a governed KPI code (see list_kpis).
        start_date: first day of the range.
        end_date: last day of the range.
        first_week: first fiscal week of the range (instead of dates).
        last_week: last fiscal week of the range (instead of dates; defaults to first_week).
    """
    scope = await caller(ctx)
    if first_week is not None or last_week is not None:
        start_date, end_date = week_dates(first_week or last_week, last_week or first_week)
    start_date = start_date or date.fromisoformat(DATA_PERIOD["start_date"])
    end_date = end_date or date.fromisoformat(DATA_PERIOD["end_date"])
    async with pools(ctx).meta.connection() as conn:
        d = await (await conn.execute("""
            SELECT kpi_id, kpi_code, kpi_name, unit, direction, evaluate_on, formula, sql_template,
                   rollup_sql_template, source_tables
            FROM app.kpi_definitions WHERE kpi_code = %s AND is_active""", (kpi_code.upper(),))).fetchone()
    if not d:
        raise ValueError(f"Unknown KPI '{kpi_code}'. Call list_kpis for valid codes.")
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date.")
    params = {"start_date": start_date, "end_date": end_date}
    t0 = time.perf_counter()
    _, rows, _ = await scoped_query(pools(ctx).agent, scope, to_psycopg(d["sql_template"]), params)
    _, rollup, _ = await scoped_query(pools(ctx).agent, scope, to_psycopg(d["rollup_sql_template"]), params)
    ms = int((time.perf_counter() - t0) * 1000)
    field = d["evaluate_on"]
    async with pools(ctx).meta.connection() as conn:
        for r in rows:
            r["status"] = (await (await conn.execute("SELECT app.kpi_status(%s, %s::varchar, %s::numeric) s",
                           (d["kpi_id"], r["store_id"], r.get(field)))).fetchone())["s"]
        roll = rollup[0] if rollup else {}
        multi = len(scope.stores) > 1
        # the roll-up's status is judged on the same field as each unit's (e.g. a variance, not the raw value)
        if multi and roll.get(field) is not None:
            roll["status"] = (await (await conn.execute("SELECT app.kpi_status(%s, NULL, %s::numeric) s",
                              (d["kpi_id"], roll[field]))).fetchone())["s"]
        targets = await _targets(conn, d["kpi_id"], list(scope.stores) if multi else
                                 [r["store_id"] for r in rows])
    if not multi:
        targets.pop("rollup", None)
    return {
        "kpi": {"code": d["kpi_code"], "name": d["kpi_name"], "unit": d["unit"], "direction": d["direction"],
                "formula": d["formula"], "status_evaluated_on": field},
        "period": {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
                   **({"fiscal_weeks": f"{first_week or last_week}-{last_week or first_week}"}
                      if first_week or last_week else {})},
        "by_store": rows,
        "rollup_across_your_stores": roll if multi else {},
        "column_units": column_units(list(rows[0]) if rows else []),
        "targets": targets,
        "status_rule": f"{d['direction']} on {field}: " + (
            "GREEN at or above green, RED below red, AMBER in between" if d["direction"] == "higher_is_better"
            else "GREEN at or below green, RED above red, AMBER in between"),
        # the title is shown to people: the KPI's name (its code is an internal id, kept in kpi_code)
        "citation": {"kind": "kpi", "kpi_code": d["kpi_code"], "title": d["kpi_name"],
                     "tables": [f"tenant.{t}" for t in d["source_tables"]], "sql": to_psycopg(d["sql_template"]),
                     "params": {k: v.isoformat() for k, v in params.items()}, "row_count": len(rows),
                     "scope": list(scope.stores), "duration_ms": ms},
    }


@mcp.tool(title="KPI by week")
async def run_kpi_by_week(ctx: Context, kpi_code: str, first_week: int = 27, last_week: int = 39) -> dict:
    """Compute a governed KPI for each fiscal week (per store, with GREEN/AMBER/RED status). Use this for
    trends and "which weeks were worst/best" questions.

    Args:
        kpi_code: e.g. "SM_01". See list_kpis.
        first_week: first fiscal week (27-39 are loaded; FY2026 Q3).
        last_week: last fiscal week.
    """
    scope = await caller(ctx)
    if not 1 <= first_week <= last_week <= 53:
        raise ValueError("Weeks must satisfy 1 <= first_week <= last_week <= 53 (data loaded: 27-39).")
    async with pools(ctx).meta.connection() as conn:
        d = await (await conn.execute("""
            SELECT kpi_id, kpi_code, kpi_name, unit, direction, evaluate_on, sql_template, source_tables
            FROM app.kpi_definitions WHERE kpi_code = %s AND is_active""", (kpi_code.upper(),))).fetchone()
        if not d:
            raise ValueError(f"Unknown KPI '{kpi_code}'. Call list_kpis for valid codes.")
        th = {r["store_id"]: r for r in await (await conn.execute(
            "SELECT store_id, green_threshold, red_threshold FROM app.kpi_thresholds WHERE kpi_id = %s",
            (d["kpi_id"],))).fetchall()}

    def status(store: str, v) -> str | None:
        t = th.get(store) or th.get(None)
        if v is None or not t:
            return None
        g, r = float(t["green_threshold"]), float(t["red_threshold"])
        if d["direction"] == "higher_is_better":
            return "GREEN" if v >= g else "RED" if v < r else "AMBER"
        return "GREEN" if v <= g else "RED" if v > r else "AMBER"

    sql_text = to_psycopg(d["sql_template"])
    t0 = time.perf_counter()
    weeks = []
    for w in range(first_week, last_week + 1):
        ws, we = week_dates(w, w)
        _, rows, _ = await scoped_query(pools(ctx).agent, scope, sql_text, {"start_date": ws, "end_date": we})
        for r in rows:
            weeks.append({"fiscal_week": w, "week_start": ws.isoformat(), "store_id": r["store_id"],
                          "value": r.get("value"), "status": status(r["store_id"], r.get(d["evaluate_on"])),
                          **{k: v for k, v in r.items() if k not in ("store_id", "value")}})
    ms = int((time.perf_counter() - t0) * 1000)
    return {
        "kpi": {"code": d["kpi_code"], "name": d["kpi_name"], "unit": d["unit"], "direction": d["direction"]},
        "weeks": weeks,
        "citation": {"kind": "kpi", "kpi_code": d["kpi_code"],
                     "title": f"{d['kpi_name']} by fiscal week (wk {first_week}-{last_week})",
                     "tables": [f"tenant.{t}" for t in d["source_tables"]], "sql": sql_text,
                     "params": {"weeks": f"{first_week}-{last_week}"}, "row_count": len(weeks),
                     "scope": list(scope.stores), "duration_ms": ms},
    }


@mcp.tool(title="SQL query")
async def run_sql(ctx: Context, sql: str, purpose: str) -> dict:
    """Run ONE read-only PostgreSQL SELECT against the tenant schema and return the rows.

    Row-level security limits results to the caller's stores automatically, so you do not need to
    filter by store unless the question asks for specific stores. Results are capped (see row_limit).
    If the query is rejected or fails, read the error, fix the SQL and try again.

    Args:
        sql: A single SELECT (CTEs allowed). Tables from get_data_catalog; unqualified or tenant.<table>.
        purpose: A short title for the result, written as a noun phrase, e.g. 'Weekly units sold and
            returned, SKU FW-1001 (weeks 27-39)'. Shown to the user above the data, so not a command
            such as 'Find ...'.
    """
    scope = await caller(ctx)
    try:
        checked = check_sql(sql, await _allowed_tables(ctx))
    except SqlRejected as e:
        raise ValueError(f"Query rejected: {e}") from e
    t0 = time.perf_counter()
    try:
        cols, rows, truncated = await scoped_query(pools(ctx).agent, scope, checked.sql,
                                                   limit=settings().sql_row_limit)
    except Exception as e:  # noqa: BLE001 - surface DB errors to the LLM so it can self-correct
        msg = getattr(getattr(e, "diag", None), "message_primary", None) or str(e)
        raise ValueError(f"Query failed in PostgreSQL: {msg}") from e
    ms = int((time.perf_counter() - t0) * 1000)
    return {
        "columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated,
        "row_limit": settings().sql_row_limit, "column_units": column_units(cols),
        "citation": {"kind": "sql", "title": result_title(purpose), "tables": checked.tables, "sql": checked.sql,
                     "row_count": len(rows), "scope": list(scope.stores), "duration_ms": ms},
    }


def _verified(ctx: Context) -> VerifiedQueryRepository:
    return VerifiedQueryRepository(pools(ctx).meta)


@mcp.tool(title="Verified search")
async def search_verified_queries(ctx: Context, question: str) -> dict:
    """Find verified queries: known-good SQL approved by the organisation, that answer a request like this one.
    Check this before writing SQL. If a match answers the request (possibly with other parameter values, e.g.
    another store or period), run it with run_verified_query instead of writing new SQL.

    Args:
        question: the data request in plain language, e.g. 'weekly net sales vs plan for S101 in September'.
    """
    scope = await caller(ctx)
    [vector] = await aembed([" ".join(question.split())[:2000]])
    hits = await _verified(ctx).search(scope.user_id, scope.persona, vector, k=settings().verified_matches,
                                       min_similarity=settings().verified_min_similarity)
    async with pools(ctx).meta.connection() as conn:
        catalog = await (await conn.execute(
            "SELECT kpi_code AS code, kpi_name AS name FROM app.kpi_definitions WHERE is_active")).fetchall()
    return {"kpis_named": [dict(k) for k in kpis_named(question, [dict(k) for k in catalog])],
            "matches": [{"query_id": h["query_id"], "name": h["name"], "description": h["description"] or "",
                         "parameters": describe_params(parse_params(h["parameters"])),
                         "similarity": h["similarity"], "answers_questions_like": h["matched_question"],
                         "tables": h["tables"]} for h in hits],
            "note": "Run a match with run_verified_query(query_id, parameters). Parameters you leave out use "
                    "their default. Write SQL with run_sql only for what no match answers."}


@mcp.tool(title="Verified query")
async def run_verified_query(ctx: Context, query_id: str, parameters: dict[str, Any] | None = None,
                             purpose: str = "") -> dict:
    """Run a verified query (from search_verified_queries) with parameter values. Values are checked against
    each parameter's type; parameters you leave out use their default. Row-level security limits results to
    the caller's stores, as for run_sql.

    Args:
        query_id: the query_id of a verified query.
        parameters: values by parameter name, e.g. {"store_id": "S103", "first_week": 31, "last_week": 35}.
        purpose: optional title for the result as a noun phrase, e.g. 'Weekly net sales vs plan, S103
            (September)'. Defaults to the query's name.
    """
    scope = await caller(ctx)
    try:
        qid = str(uuid.UUID(str(query_id).strip()))
    except ValueError:
        raise ValueError(f"'{query_id}' is not a verified query id. Use a query_id from search_verified_queries.") from None
    q = await _verified(ctx).approved(qid, scope.user_id, scope.persona)
    if not q:
        raise ValueError("No approved verified query with that id is available to this user. Search again, or "
                         "write the SQL with run_sql.")
    params = parse_params(q["parameters"])
    try:
        values = resolve_values(params, parameters)
        checked = check_sql(render(q["sql_template"], params, values), await _allowed_tables(ctx))
    except TemplateError as e:
        raise ValueError(f"{e} Parameters: {describe_params(params)}") from e
    except SqlRejected as e:
        raise ValueError(f"Verified query rejected by the SQL guard: {e}") from e
    t0 = time.perf_counter()
    try:
        cols, rows, truncated = await scoped_query(pools(ctx).agent, scope, checked.sql,
                                                   limit=settings().sql_row_limit)
    except Exception as e:  # noqa: BLE001
        msg = getattr(getattr(e, "diag", None), "message_primary", None) or str(e)
        raise ValueError(f"Verified query failed in PostgreSQL: {msg}. Write the SQL with run_sql instead.") from e
    ms = int((time.perf_counter() - t0) * 1000)
    shown = ", ".join(f"{k} {', '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in values.items())
    return {
        "columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated,
        "row_limit": settings().sql_row_limit, "verified_query": q["name"],
        "citation": {"kind": "sql", "title": result_title(purpose) if purpose.strip() else
                     (f"{q['name']} ({shown})" if shown else q["name"]),
                     "tables": checked.tables, "sql": checked.sql, "params": values, "row_count": len(rows),
                     "scope": list(scope.stores), "duration_ms": ms,
                     "verified": {"query_id": q["query_id"], "name": q["name"], "version": q["version"]}},
    }


def main() -> None:
    serve(mcp, settings().mcp_tenant_port)


if __name__ == "__main__":
    main()
