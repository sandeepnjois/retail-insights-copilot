"""Run governed KPI SQL (from app.kpi_definitions / kpi_catalog.yaml) against tenant data."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

_PARAM = re.compile(r"(?<!:):([a-z_]+)")


def to_psycopg(sql_text: str) -> str:
    """Catalog SQL uses portable :name params; psycopg binds %(name)s."""
    return _PARAM.sub(r"%(\1)s", sql_text)


def run_kpi_sql(conn: psycopg.Connection, sql_template: str, data_schema: str,
                start_date: date, end_date: date,
                scope_ids: list[str] | None = None, scope_column: str = "") -> list[dict[str, Any]]:
    """Execute a KPI template in the tenant's schema. If scope_ids is given, rows are restricted to those scope units
    (their id in `scope_column`): application-level scope, for scripts that run as the schema owner."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql.SQL("SET LOCAL search_path = {}").format(sql.Identifier(data_schema)))
        cur.execute(to_psycopg(sql_template), {"start_date": start_date, "end_date": end_date})
        rows = cur.fetchall()
        cur.execute("RESET search_path")
    if scope_ids is not None:
        rows = [r for r in rows if r.get(scope_column) in scope_ids]
    return rows
