"""Spreadsheet sheets as SQL tables: Parquet in the object store, queried with DuckDB.

Ingestion:  pandas sheet -> DuckDB -> Parquet bytes (+ column types)       -> object store
Query:      Parquet (cached locally) -> in-memory DuckDB, one table per sheet of the files
            attached to the conversation -> LLM-written SELECT

LLM-written SQL is checked in layers, like the Postgres path (security/sql_guard.py):
  1. sqlglot guard: one read-only query, only the conversation's tables, no table functions
  2. sandbox: a fresh in-memory DuckDB per query; after the tables are loaded, external access
     (files, URLs, extensions) is switched off and the configuration is locked
  3. limits: memory, threads, a wall-clock timeout (interrupt) and a row cap
"""

from __future__ import annotations

import os
import tempfile
import threading
from dataclasses import dataclass

import duckdb
import pandas as pd
import sqlglot
from sqlglot import exp

from retail_insights_copilot.security.sql_guard import SqlRejected

_FORBIDDEN = ("Insert", "Update", "Delete", "Drop", "Create", "Alter", "Command", "Merge", "TruncateTable", "Into",
              "Set", "Copy", "Grant", "Use", "Pragma", "Attach", "Detach", "Install", "Export", "LoadData")
FORBIDDEN_NODES = tuple(getattr(exp, n) for n in _FORBIDDEN if hasattr(exp, n))   # names vary by sqlglot version
FORBIDDEN_FUNCS = {"getenv", "current_setting", "read_csv", "read_csv_auto", "read_parquet", "read_json",
                   "read_json_auto", "read_text", "read_blob", "glob", "parquet_scan", "query", "query_table",
                   "sniff_csv", "duckdb_settings", "duckdb_secrets", "duckdb_extensions", "load_extension"}


def to_parquet(df: pd.DataFrame) -> tuple[bytes, list[dict]]:
    """Parquet bytes and [{name, type}] for one sheet. Whole-number float columns become BIGINT."""
    con = duckdb.connect()
    try:
        con.register("sheet", df)
        sel = []
        for c in df.columns:
            s = df[c]
            q = '"' + c.replace('"', '""') + '"'
            if pd.api.types.is_float_dtype(s) and s.notna().any() and bool((s.dropna() % 1 == 0).all()) \
                    and s.dropna().abs().max() < 2**53:
                sel.append(f"CAST({q} AS BIGINT) AS {q}")
            elif pd.api.types.is_datetime64_any_dtype(s) and s.notna().any() and bool((s.dropna() == s.dropna().dt.normalize()).all()):
                sel.append(f"CAST({q} AS DATE) AS {q}")       # dates without a time of day
            else:
                sel.append(q)
        con.execute(f"CREATE TABLE t AS SELECT {', '.join(sel)} FROM sheet")
        cols = [{"name": r[0], "type": _short(r[1])} for r in con.execute("DESCRIBE t").fetchall()]
        fd, path = tempfile.mkstemp(suffix=".parquet")
        os.close(fd)
        try:
            con.execute(f"COPY t TO '{path}' (FORMAT parquet, COMPRESSION zstd)")
            with open(path, "rb") as f:
                return f.read(), cols
        finally:
            os.unlink(path)
    finally:
        con.close()


def _short(t: str) -> str:
    t = t.upper()
    return ("integer" if "INT" in t else "number" if t in ("DOUBLE", "FLOAT", "REAL") or t.startswith("DECIMAL")
            else "timestamp" if "TIMESTAMP" in t else "date" if t == "DATE" else "boolean" if t == "BOOLEAN" else "text")


@dataclass(frozen=True)
class CheckedQuery:
    sql: str
    tables: list[str]


def check_duckdb_sql(sql_text: str, allowed_tables: set[str]) -> CheckedQuery:
    text = sql_text.strip().rstrip(";").strip()
    if not text:
        raise SqlRejected("Empty query.")
    try:
        statements = [s for s in sqlglot.parse(text, read="duckdb") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise SqlRejected(f"Could not parse the SQL (DuckDB dialect): {str(e).splitlines()[0]}") from e
    if len(statements) != 1:
        raise SqlRejected("Send exactly one SELECT statement (no semicolon-separated batches).")
    root = statements[0]
    if not isinstance(root, exp.Query):
        raise SqlRejected("Only read queries (SELECT / WITH ... SELECT / UNION) are allowed.")
    for node in root.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise SqlRejected(f"{type(node).__name__.upper()} is not allowed; this is a read-only connection.")
        if isinstance(node, exp.Func):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if name in FORBIDDEN_FUNCS:
                raise SqlRejected(f"Function {name}() is not allowed. Query the listed tables directly.")
    ctes = {c.alias_or_name.lower() for c in root.find_all(exp.CTE)}
    used: set[str] = set()
    for t in root.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):
            raise SqlRejected("Table functions are not allowed. Query the listed tables directly.")
        name = t.name.lower()
        if t.db:
            raise SqlRejected(f"Use unqualified table names (e.g. {name}), not '{t.db}.{name}'.")
        if name in ctes:
            continue
        if name not in allowed_tables:
            raise SqlRejected(f"Unknown table '{name}'. Available tables: {', '.join(sorted(allowed_tables)) or 'none'}.")
        used.add(name)
    if not used:
        raise SqlRejected("The query must read from at least one of the uploaded tables.")
    return CheckedQuery(text, sorted(used))


def _jsonable(v):
    if v is None or isinstance(v, (str, int, bool)):
        return v
    if isinstance(v, float):
        return None if v != v else round(v, 6)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return str(v)


def run_query(tables: dict[str, str], sql: str, limit: int, timeout_s: float = 15) -> tuple[list[str], list[dict], bool]:
    """Run one checked SELECT over {table name: local parquet path} in a locked-down DuckDB.
    Blocking; call from a worker thread. Returns (columns, rows, truncated)."""
    con = duckdb.connect(":memory:", config={"threads": 2, "memory_limit": "512MB"})
    timer = threading.Timer(timeout_s, con.interrupt)
    try:
        for name, path in tables.items():
            con.execute(f'CREATE TABLE "{name}" AS SELECT * FROM read_parquet(?)', [path])
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
        timer.start()
        try:
            cur = con.execute(sql)
        except duckdb.InterruptException as e:
            raise ValueError(f"Query took longer than {timeout_s:.0f}s and was stopped. Aggregate more or filter.") from e
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(limit + 1)
    finally:
        timer.cancel()
        con.close()
    truncated = len(rows) > limit
    return cols, [{c: _jsonable(v) for c, v in zip(cols, r, strict=True)} for r in rows[:limit]], truncated
