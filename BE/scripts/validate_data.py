"""
Validate the generated silver data and run every KPI in data/kpis/kpi_catalog.yaml.

  uv run python scripts/validate_data.py                       # full FY26 Q3
  uv run python scripts/validate_data.py 2026-08-23 2026-09-19 # any date range
"""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

import duckdb
import yaml

ROOT = Path(__file__).resolve().parents[2]  # repo root (BE/scripts/..)
DATA = ROOT / "data"


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for f in sorted((DATA / "structured").glob("*.csv")):
        con.execute(f"CREATE VIEW {f.stem} AS SELECT * FROM read_csv_auto('{f}')")
    con.execute(f"CREATE SCHEMA security; CREATE VIEW security.user_access AS "
                f"SELECT * FROM read_csv_auto('{DATA / 'security' / 'user_access.csv'}')")
    return con


CHECKS = {
    "PK dim_store": "SELECT COUNT(*) - COUNT(DISTINCT store_id) FROM dim_store",
    "PK dim_product": "SELECT COUNT(*) - COUNT(DISTINCT sku) FROM dim_product",
    "PK dim_employee": "SELECT COUNT(*) - COUNT(DISTINCT employee_id) FROM dim_employee",
    "PK fact_store_daily": "SELECT COUNT(*) - COUNT(DISTINCT (store_id, business_date)) FROM fact_store_daily",
    "PK fact_sales_weekly": "SELECT COUNT(*) - COUNT(DISTINCT (store_id, sku, fiscal_week)) FROM fact_sales_weekly",
    "PK fact_inventory_weekly": "SELECT COUNT(*) - COUNT(DISTINCT (store_id, sku, fiscal_week)) FROM fact_inventory_weekly",
    "PK fact_sales_plan": "SELECT COUNT(*) - COUNT(DISTINCT (store_id, fiscal_week)) FROM fact_sales_plan",
    "FK sales.sku -> product": "SELECT COUNT(*) FROM fact_sales_weekly s ANTI JOIN dim_product p USING (sku)",
    "FK inventory.sku -> product": "SELECT COUNT(*) FROM fact_inventory_weekly s ANTI JOIN dim_product p USING (sku)",
    "FK facts.store_id -> store": """SELECT COUNT(*) FROM (SELECT store_id FROM fact_store_daily UNION ALL
            SELECT store_id FROM fact_sales_weekly UNION ALL SELECT store_id FROM fact_inventory_weekly
            UNION ALL SELECT store_id FROM fact_sales_plan) f ANTI JOIN dim_store USING (store_id)""",
    "FK store.manager -> employee": "SELECT COUNT(*) FROM dim_store s ANTI JOIN dim_employee e ON s.store_manager_employee_id = e.employee_id",
    "FK user_access.employee -> employee": "SELECT COUNT(*) FROM security.user_access u ANTI JOIN dim_employee e USING (employee_id)",
    "Recon daily vs weekly net sales (cents)": """SELECT ROUND(ABS((SELECT SUM(net_sales) FROM fact_store_daily)
            - (SELECT SUM(net_sales) FROM fact_sales_weekly)) * 100)""",
    "Recon daily vs weekly units": "SELECT (SELECT SUM(units_sold) FROM fact_store_daily) - (SELECT SUM(units_sold) FROM fact_sales_weekly)",
    "Recon sales vs inventory units sold": """SELECT COUNT(*) FROM fact_sales_weekly s JOIN fact_inventory_weekly i
            USING (store_id, sku, fiscal_week) WHERE s.units_sold <> i.units_sold""",
    "Inventory roll-forward breaks": """SELECT COUNT(*) FROM fact_inventory_weekly WHERE end_on_hand_units <>
            begin_on_hand_units + units_received - units_sold + units_returned_to_stock - shrink_units""",
    "Inventory continuity (end wk n = begin wk n+1)": """SELECT COUNT(*) FROM fact_inventory_weekly a JOIN fact_inventory_weekly b
            ON a.store_id = b.store_id AND a.sku = b.sku AND b.fiscal_week = a.fiscal_week + 1
            WHERE a.end_on_hand_units <> b.begin_on_hand_units""",
    "Negative on-hand": "SELECT COUNT(*) FROM fact_inventory_weekly WHERE end_on_hand_units < 0",
    "Net sales identity (gross - disc - returns)": """SELECT COUNT(*) FROM fact_sales_weekly
            WHERE ABS(gross_sales - discount_amount - return_amount - net_sales) > 0.011""",
    "Transactions <= traffic": "SELECT COUNT(*) FROM fact_store_daily WHERE transaction_count > foot_traffic",
}

PARAM = re.compile(r"(?<!:):([a-z_]+)")


def to_duckdb(sql: str) -> str:
    """Catalog SQL uses portable :name params; DuckDB binds $name."""
    return PARAM.sub(r"$\1", sql)


OP = re.compile(r"(>=|<=|>|<)\s*(-?[\d.]+)")


def rag(value: float, th: dict) -> str:
    for color in ("green", "red"):
        m = OP.search(str(th[color]))
        op, x = m.group(1), float(m.group(2))
        ok = {">=": value >= x, "<=": value <= x, ">": value > x, "<": value < x}[op]
        if ok:
            return color.upper()
    return "AMBER"


def thresholds_for(kpi: dict, store_id: str) -> dict:
    th = kpi["thresholds"]
    if "by_store" in th:
        return th["by_store"].get(store_id, th.get("default"))
    return th.get("default", th)


def main() -> None:
    start = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date(2026, 8, 2)
    end = date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else date(2026, 10, 31)
    con = connect()

    print("\n== Data integrity checks (expect 0) ==")
    failed = 0
    for name, sql in CHECKS.items():
        v = con.execute(sql).fetchone()[0]
        failed += bool(v)
        print(f"  [{'OK ' if not v else 'FAIL'}] {name:<48} {v}")

    catalog = yaml.safe_load((DATA / "kpis" / "kpi_catalog.yaml").read_text())
    params = {"start_date": start, "end_date": end}
    print(f"\n== KPI scorecard {start} .. {end} ==")
    for kpi in catalog["kpis"]:
        rows = con.execute(to_duckdb(kpi["sql"]), params).fetchdf()
        roll = con.execute(to_duckdb(kpi["rollup_sql"]), params).fetchdf().iloc[0].to_dict()
        field = kpi.get("evaluate_on", "value")
        cells = [f"{r.store_id}={r.value:g} {rag(r[field], thresholds_for(kpi, r.store_id))[0]}"
                 for _, r in rows.iterrows()]
        extra = ", ".join(f"{k}={v:g}" for k, v in roll.items() if k != "value")
        print(f"  {kpi['id']} {kpi['name']:<32} district={roll['value']:g}"
              f"{' (' + extra + ')' if extra else ''}\n        " + " | ".join(cells))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
