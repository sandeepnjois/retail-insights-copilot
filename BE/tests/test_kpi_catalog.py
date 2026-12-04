"""KPI catalog (the governed semantic layer): every KPI's SQL and roll-up SQL run, and they agree in shape.

The roll-up (the KPI across all of a user's scope) must return the same measures as the per-unit SQL: the value
and the components it is computed from (numerator, denominator, plan, variance, ...). Otherwise an answer about
the whole scope has a value but nothing to explain it with, and the model is tempted to fill the gap (e.g. state a
plan the query never returned). Status is evaluated on `evaluate_on`, so the roll-up must return that field too.

Runs without services: the SQL executes on DuckDB over data/structured/*.csv (the same SQL runs on Postgres).
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import duckdb
import pytest
import yaml

DATA = Path(__file__).resolve().parents[2] / "data"
CATALOG = yaml.safe_load((DATA / "kpis" / "kpi_catalog.yaml").read_text())
KPIS = CATALOG["kpis"]
_RANK = re.compile(r"(^|_)rank(_|$)")


@pytest.fixture(scope="module")
def con():
    c = duckdb.connect()
    for f in (DATA / "structured").glob("*.csv"):
        c.execute(f"CREATE VIEW {f.stem} AS SELECT * FROM read_csv_auto('{f}')")
    return c


def period(con) -> tuple[date, date]:
    """The whole data window, from the data itself (no use-case dates in the test)."""
    lo, hi = con.execute("SELECT MIN(week_start_date), MAX(week_end_date) FROM fact_sales_plan").fetchone()
    return lo, hi


def run(con, sql: str, start: date, end: date) -> tuple[list[str], list[tuple]]:
    sql = sql.replace(":start_date", f"DATE '{start}'").replace(":end_date", f"DATE '{end}'")
    cur = con.execute(sql)
    return [d[0] for d in cur.description], cur.fetchall()


@pytest.mark.parametrize("kpi", KPIS, ids=[k["id"] for k in KPIS])
def test_rollup_returns_the_same_measures(con, kpi):
    start, end = period(con)
    cols, rows = run(con, kpi["sql"], start, end)
    rcols, rrows = run(con, kpi["rollup_sql"], start, end)
    assert rows and len(rrows) == 1, "per-unit SQL returns rows and the roll-up exactly one row"
    numeric = {c for i, c in enumerate(cols)
               if all(r[i] is None or isinstance(r[i], (int, float)) or hasattr(r[i], "as_integer_ratio")
                      for r in rows)}
    # identities / labels (non-numeric) and per-unit ranks have no roll-up equivalent
    expected = {c for c in numeric if not _RANK.search(c)}
    missing = expected - set(rcols)
    assert not missing, f"{kpi['id']} roll-up lacks {sorted(missing)} (per-unit SQL returns them)"
    assert kpi.get("evaluate_on", "value") in rcols, "status is evaluated on a field the roll-up must return"
