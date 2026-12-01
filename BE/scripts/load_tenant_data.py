"""
Create the `tenant` schema in Postgres and load it: silver CSVs from data/structured/,
SOP knowledge base (chunked + embedded) from data/sops/, RLS + the agent read-only role.

Idempotent: the schema is dropped and recreated from db/tenant/*.sql, then all tables are
bulk-loaded with COPY in a single transaction (deferred FKs cover the store <-> employee
cycle). Post-load checks confirm row counts, reconciliation and RLS behaviour.

  docker compose up -d --wait
  uv run python scripts/load_tenant_data.py              # data + SOPs (needs LLM key for embeddings)
  uv run python scripts/load_tenant_data.py --skip-sops  # data only
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

from psycopg import sql

from retail_insights_copilot.config import settings
from retail_insights_copilot.db import BE_ROOT, REPO_ROOT, connect

DDL_FILES = sorted((BE_ROOT / "db" / "tenant").glob("[0-9][0-9][0-9]_*.sql"))
DATA = REPO_ROOT / "data" / "structured"

# Load order respects FKs (store <-> employee cycle is deferred)
TABLES = ["dim_store", "dim_employee", "dim_product", "fact_sales_plan",
          "fact_store_daily", "fact_sales_weekly", "fact_inventory_weekly"]

CHECKS = {
    "daily vs weekly net sales, per store-week (cents off)": """
        SELECT COALESCE(SUM(ABS(d.ns - w.ns)) * 100, 0) FROM
          (SELECT store_id, fiscal_week, SUM(net_sales) ns FROM tenant.fact_store_daily GROUP BY 1, 2) d
          FULL JOIN
          (SELECT store_id, fiscal_week, SUM(net_sales) ns FROM tenant.fact_sales_weekly GROUP BY 1, 2) w
          USING (store_id, fiscal_week)""",
    "daily vs weekly units": """
        SELECT (SELECT SUM(units_sold) FROM tenant.fact_store_daily)
             - (SELECT SUM(units_sold) FROM tenant.fact_sales_weekly)""",
    "sales vs inventory units_sold mismatches": """
        SELECT COUNT(*) FROM tenant.fact_sales_weekly s
        JOIN tenant.fact_inventory_weekly i USING (store_id, sku, fiscal_week)
        WHERE s.units_sold <> i.units_sold""",
    "inventory continuity breaks (end wk n <> begin wk n+1)": """
        SELECT COUNT(*) FROM tenant.fact_inventory_weekly a
        JOIN tenant.fact_inventory_weekly b
          ON b.store_id = a.store_id AND b.sku = a.sku AND b.fiscal_week = a.fiscal_week + 1
        WHERE a.end_on_hand_units <> b.begin_on_hand_units""",
    "net sales identity breaks (gross - disc - returns)": """
        SELECT COUNT(*) FROM tenant.fact_sales_weekly
        WHERE gross_sales - discount_amount - return_amount <> net_sales""",
    "actual weeks without a plan row": """
        SELECT COUNT(*) FROM (SELECT DISTINCT store_id, fiscal_week FROM tenant.fact_store_daily) a
        WHERE NOT EXISTS (SELECT 1 FROM tenant.fact_sales_plan p
                          WHERE p.store_id = a.store_id AND p.fiscal_week = a.fiscal_week)""",
}


def csv_rows(path: Path) -> tuple[list[str], int]:
    with path.open(newline="") as f:
        r = csv.reader(f)
        header = next(r)
        return header, sum(1 for _ in r)


def ensure_agent_role(cur) -> None:
    """Least-privilege role for agent-generated SQL: login, read-only, time-boxed, no RLS bypass."""
    s = settings()
    if not s.pg_agent_password:
        raise SystemExit("POSTGRES_AGENT_PASSWORD is not set in .env")
    role, pw = sql.Identifier(s.pg_agent_user), sql.Literal(s.pg_agent_password)
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (s.pg_agent_user,))
    verb = "ALTER" if cur.fetchone() else "CREATE"
    cur.execute(sql.SQL(verb + " ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}")
                .format(role, pw))
    cur.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(role))
    cur.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(role, sql.Literal(f"{s.sql_timeout_ms}ms")))
    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(s.pg_db), role))


def check_rls() -> list[tuple[str, bool, str]]:
    """Connect as the agent role and confirm the policies behave."""
    out = []
    with connect("agent") as c:
        def q(stores, level, persona, query):
            with c.transaction():
                c.execute("SELECT set_config('app.allowed_stores', %s, true), set_config('app.access_level', %s, true),"
                          " set_config('app.persona', %s, true)", (stores, level, persona))
                return c.execute(query).fetchone()[0]
        n = q("", "", "", "SELECT COUNT(DISTINCT store_id) FROM tenant.fact_store_daily")
        out.append(("no scope set -> no rows", n == 0, str(n)))
        n = q("S101", "STORE", "store_manager", "SELECT string_agg(DISTINCT store_id, ',') FROM tenant.fact_sales_weekly")
        out.append(("S101 manager sees only S101", n == "S101", str(n)))
        n = q("S101,S102,S103,S104", "DISTRICT", "district_manager", "SELECT COUNT(DISTINCT store_id) FROM tenant.dim_store")
        out.append(("district manager sees 4 stores", n == 4, str(n)))
        n = q("S101", "STORE", "store_manager", "SELECT COUNT(*) FROM tenant.dim_employee WHERE store_id IS NULL")
        out.append(("store manager can't see district staff", n == 0, str(n)))
        n = q("S101", "STORE", "store_manager", "SELECT COUNT(*) FROM tenant.dim_product")
        out.append(("products visible to everyone", n == 40, str(n)))
        try:
            with c.transaction():
                c.execute("CREATE TABLE tenant.x (a int)")
            out.append(("agent role cannot write", False, "write succeeded"))
        except Exception as e:  # noqa: BLE001
            out.append(("agent role cannot write", True, type(e).__name__))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-sops", action="store_true", help="don't (re)load the SOP knowledge base")
    args = ap.parse_args()
    t0 = time.perf_counter()
    with connect() as conn:
        with conn.cursor() as cur:
            ensure_agent_role(cur)
            for ddl in DDL_FILES:
                cur.execute(ddl.read_text())
                print(f"Applied {ddl.relative_to(REPO_ROOT)}")

            expected: dict[str, int] = {}
            for table in TABLES:
                path = DATA / f"{table}.csv"
                header, n = csv_rows(path)
                expected[table] = n
                cols = ", ".join(header)
                with path.open("rb") as f, cur.copy(
                        f"COPY tenant.{table} ({cols}) FROM STDIN WITH (FORMAT csv, HEADER true)") as cp:
                    while chunk := f.read(1 << 16):
                        cp.write(chunk)
            cur.execute("SET CONSTRAINTS ALL IMMEDIATE")  # surface FK errors before commit
        conn.commit()

        if not args.skip_sops:
            from retail_insights_copilot.adapters.postgres import load_sops   # pgvector knowledge base
            print("\nSOP knowledge base (chunk + embed)")
            kb = load_sops(conn)
            conn.commit()
            print(f"  {kb['documents']} documents, {kb['chunks']} chunks embedded")
        conn.execute("ANALYZE")
        conn.commit()

        ok = True
        print("\nRow counts (postgres vs csv)")
        with conn.cursor() as cur:
            for table in TABLES:
                cur.execute(f"SELECT COUNT(*) FROM tenant.{table}")
                got = cur.fetchone()[0]
                ok &= got == expected[table]
                print(f"  [{'OK ' if got == expected[table] else 'FAIL'}] tenant.{table:<24} {got:>6,}")

            print("\nReconciliation checks (expect 0)")
            for name, sql in CHECKS.items():
                cur.execute(sql)
                v = cur.fetchone()[0] or 0
                ok &= v == 0
                print(f"  [{'OK ' if v == 0 else 'FAIL'}] {name:<56} {v}")

            print("\nRow-level security (as the agent role)")
            for name, passed, detail in check_rls():
                ok &= passed
                print(f"  [{'OK ' if passed else 'FAIL'}] {name:<56} {detail}")

            cur.execute("SELECT pg_size_pretty(SUM(pg_total_relation_size(c.oid))) FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'tenant'")
            print(f"\nSchema size {cur.fetchone()[0]} | loaded in {time.perf_counter() - t0:.1f}s")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
