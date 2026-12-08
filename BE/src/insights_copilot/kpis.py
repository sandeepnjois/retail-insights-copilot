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


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def kpi_aliases(name: str, code: str = "") -> list[str]:
    """How people refer to a KPI, derived from its catalog name: the name without parenthetical qualifiers
    ("Gross Margin % (vs Plan)" -> "gross margin"), a short acronym given in parentheses ("Sales per Labor Hour
    (SPLH)" -> "splh"), and its code. No use-case word lists: everything comes from the catalog."""
    out = []
    base = _norm(re.sub(r"\([^)]*\)", " ", name))
    if base:
        out.append(base)
    for inner in re.findall(r"\(([^)]*)\)", name):
        if re.fullmatch(r"[A-Za-z]{2,6}", inner.strip()):
            out.append(inner.strip().lower())
    if code:
        out.append(_norm(code))
    return list(dict.fromkeys(a for a in out if a))


def kpis_named(text: str, kpis: list[dict]) -> list[dict]:
    """The governed KPIs ({code, name}) a request names, by whole-word match of an alias; longest alias wins when
    one is contained in another (e.g. "net sales vs plan" over "net sales")."""
    t = f" {_norm(text)} "
    hits = []
    for k in kpis:
        found = [a for a in kpi_aliases(k["name"], k.get("code", "")) if f" {a} " in t]
        if found:
            hits.append((max(len(a) for a in found), k))
    hits.sort(key=lambda h: -h[0])
    return [k for _, k in hits]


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
