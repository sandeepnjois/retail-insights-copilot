"""Static checks on LLM-generated SQL before it reaches the analytics store.

This is one layer of defence in depth, not the only one:
  1. sql_guard     - one read-only SELECT, known tables only, no dangerous functions
  2. the store     - what the analytics store adapter guarantees (ports/analytics.py), e.g. for Postgres:
                     a SELECT-only role, a READ ONLY transaction, a statement timeout, and row-level security
                     filtering every store-scoped table to the user's stores
The SQL is parsed in the store's dialect, and the store adds its dialect's dangerous functions to the deny list. The
guard also extracts the tables a query touched, which become the answer's citations.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import sqlglot
from sqlglot import exp

if TYPE_CHECKING:
    from retail_insights_copilot.ports.analytics import AnalyticsStore

FORBIDDEN_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command,
                   exp.Merge, exp.TruncateTable, exp.Into, exp.Set, exp.Copy, exp.Grant, exp.Use)
FORBIDDEN_FUNCS = {"copy", "sleep", "load_file", "xp_cmdshell", "openrowset", "opendatasource", "openquery"}


class SqlRejected(ValueError):
    """Raised with a message written for the LLM, so it can fix the query and retry."""


@dataclass(frozen=True)
class CheckedSql:
    sql: str
    tables: list[str]          # qualified with the store's schema, e.g. tenant.fact_store_daily


def check_sql(sql_text: str, allowed_tables: set[str], store: AnalyticsStore) -> CheckedSql:
    """`store` supplies the dialect, the one schema SQL may name, and dialect-specific forbidden functions."""
    text = sql_text.strip().rstrip(";").strip()
    if not text:
        raise SqlRejected("Empty query.")
    forbidden = FORBIDDEN_FUNCS | {f.lower() for f in store.forbidden_functions}
    prefixes = tuple(p.lower() for p in store.forbidden_function_prefixes)
    schema = (store.schema or "").lower()
    try:
        statements = [s for s in sqlglot.parse(text, read=store.dialect) if s is not None]
    except sqlglot.errors.ParseError as e:
        raise SqlRejected(f"Could not parse the SQL ({store.dialect_label}): {str(e).splitlines()[0]}") from e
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
            if name in forbidden or (prefixes and name.startswith(prefixes)):
                raise SqlRejected(f"Function {name}() is not allowed.")

    ctes = {c.alias_or_name.lower() for c in root.find_all(exp.CTE)}
    used: set[str] = set()
    for t in root.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):
            continue                                   # table functions, e.g. generate_series(...)
        name, table_schema = t.name.lower(), (t.db or "").lower()
        if not table_schema and name in ctes:
            continue
        if t.args.get("catalog") or table_schema not in ("", schema):
            where = ".".join(p for p in ((t.catalog or ""), table_schema) if p)
            raise SqlRejected(f"'{where}' is not available. Use the tables from get_data_catalog (unqualified"
                              f"{f' or {schema}.<table>' if schema else ''}).")
        if name not in allowed_tables:
            raise SqlRejected(f"Unknown table '{name}'. Call get_data_catalog to see the available tables.")
        used.add(f"{schema}.{name}" if schema else name)
    if not used:
        raise SqlRejected("The query must read from at least one table from get_data_catalog.")
    return CheckedSql(text, sorted(used))
