"""Static checks on LLM-generated SQL before it reaches Postgres.

This is one layer of defence in depth, not the only one:
  1. sql_guard     - one read-only SELECT, known tenant tables only, no dangerous functions
  2. DB role       - copilot_agent_ro: SELECT on tenant only, default read-only, statement timeout
  3. Transaction   - executed inside READ ONLY, with SET LOCAL scope
  4. RLS           - Postgres filters every store-scoped table to the user's stores
The guard also extracts the tables a query touched, which become the answer's citations.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

FORBIDDEN_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command,
                   exp.Merge, exp.TruncateTable, exp.Into, exp.Set, exp.Copy, exp.Grant, exp.Use)
FORBIDDEN_FUNCS = {"set_config", "current_setting", "dblink", "dblink_exec", "lo_import", "lo_export",
                   "query_to_xml", "table_to_xml", "cursor_to_xml", "copy", "txid_current"}
ALLOWED_SCHEMAS = {"", "tenant"}


class SqlRejected(ValueError):
    """Raised with a message written for the LLM, so it can fix the query and retry."""


@dataclass(frozen=True)
class CheckedSql:
    sql: str
    tables: list[str]          # fully qualified, e.g. tenant.fact_store_daily


def check_sql(sql_text: str, allowed_tables: set[str]) -> CheckedSql:
    text = sql_text.strip().rstrip(";").strip()
    if not text:
        raise SqlRejected("Empty query.")
    try:
        statements = [s for s in sqlglot.parse(text, read="postgres") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise SqlRejected(f"Could not parse the SQL (PostgreSQL dialect): {str(e).splitlines()[0]}") from e
    if len(statements) != 1:
        raise SqlRejected("Send exactly one SELECT statement (no semicolon-separated batches).")
    root = statements[0]
    if not isinstance(root, exp.Query):
        raise SqlRejected("Only read queries (SELECT / WITH ... SELECT / UNION) are allowed.")
    for node in root.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise SqlRejected(f"{type(node).__name__.upper()} is not allowed; this is a read-only analytics connection.")
        if isinstance(node, exp.Func):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if name in FORBIDDEN_FUNCS or name.startswith("pg_"):
                raise SqlRejected(f"Function {name}() is not allowed.")

    ctes = {c.alias_or_name.lower() for c in root.find_all(exp.CTE)}
    used: set[str] = set()
    for t in root.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):
            continue                                   # table functions, e.g. generate_series(...)
        name, schema = t.name.lower(), (t.db or "").lower()
        if not schema and name in ctes:
            continue
        if schema not in ALLOWED_SCHEMAS:
            raise SqlRejected(f"Schema '{schema}' is not available. Use tables from the tenant schema only.")
        if name not in allowed_tables:
            raise SqlRejected(f"Unknown table '{name}'. Call get_data_catalog to see the available tables.")
        used.add(f"tenant.{name}")
    if not used:
        raise SqlRejected("The query must read from at least one tenant table.")
    return CheckedSql(text, sorted(used))
