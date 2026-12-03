"""
Create the `tenant` schema in Postgres and load the active use-case pack into it (USECASE, default `retail`):
the pack's tenant DDL and CSVs, its knowledge documents (chunked + embedded), RLS + the agent read-only role.

Idempotent: the platform's BE/db/tenant/000_platform.sql drops and recreates the schema, then the pack's DDL
(usecase.yaml binding.tenant.ddl) runs, then BE/db/tenant/900_knowledge.sql. Tables are bulk-loaded with COPY in one
transaction (deferred FKs cover circular references). Post-load checks: row counts, the pack's reconciliation checks
(binding.tenant.checks) and RLS checks run as the agent role (binding.tenant.rls_checks).

  docker compose up -d --wait
  uv run python scripts/load_tenant_data.py                  # data + knowledge (needs LLM key for embeddings)
  uv run python scripts/load_tenant_data.py --skip-knowledge # data only
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

from psycopg import sql

from insights_copilot.config import settings
from insights_copilot.db import BE_ROOT, REPO_ROOT, connect
from insights_copilot.usecase import ident, usecase

PLATFORM_DDL = BE_ROOT / "db" / "tenant"


def ddl_files() -> list[Path]:
    """Platform 000_*, then the pack's DDL in its listed order, then the platform's 900_*."""
    uc = usecase()
    pack = [uc.file(f) for f in uc.tenant.get("ddl") or []]
    return [*sorted(PLATFORM_DDL.glob("0[0-9][0-9]_*.sql")), *pack, *sorted(PLATFORM_DDL.glob("9[0-9][0-9]_*.sql"))]


def _show(p: Path) -> str:
    return str(p.relative_to(REPO_ROOT)) if p.is_relative_to(REPO_ROOT) else str(p)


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
    """Connect as the agent role and confirm the pack's policies behave (binding.tenant.rls_checks)."""
    out = []
    with connect("agent") as c:
        def q(scope, level, persona, query):
            with c.transaction():
                c.execute("SELECT set_config('app.allowed_scope', %s, true), set_config('app.access_level', %s, true),"
                          " set_config('app.persona', %s, true)", (scope, level, persona))
                return c.execute(query).fetchone()[0]
        for chk in usecase().tenant.get("rls_checks") or []:
            got = q(str(chk.get("scope") or ""), str(chk.get("level") or ""), str(chk.get("persona") or ""), chk["sql"])
            out.append((chk["name"], str(got) == str(chk["expect"]), str(got)))
        try:
            with c.transaction():
                c.execute("CREATE TABLE tenant.x (a int)")
            out.append(("agent role cannot write", False, "write succeeded"))
        except Exception as e:  # noqa: BLE001
            out.append(("agent role cannot write", True, type(e).__name__))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-knowledge", action="store_true", help="don't (re)load the knowledge base")
    args = ap.parse_args()
    uc = usecase()
    tables = [ident(t, "tenant.tables") for t in uc.tenant.get("tables") or []]
    data = uc.file(uc.tenant.get("data") or "data")
    print(f"Use case: {uc.name} ({_show(uc.dir)})")
    t0 = time.perf_counter()
    with connect() as conn:
        with conn.cursor() as cur:
            ensure_agent_role(cur)
            for ddl in ddl_files():
                cur.execute(ddl.read_text())
                print(f"Applied {_show(ddl)}")

            expected: dict[str, int] = {}
            for table in tables:
                path = data / f"{table}.csv"
                header, n = csv_rows(path)
                expected[table] = n
                cols = ", ".join(header)
                with path.open("rb") as f, cur.copy(
                        f"COPY tenant.{table} ({cols}) FROM STDIN WITH (FORMAT csv, HEADER true)") as cp:
                    while chunk := f.read(1 << 16):
                        cp.write(chunk)
            cur.execute("SET CONSTRAINTS ALL IMMEDIATE")  # surface FK errors before commit
        conn.commit()

        if not args.skip_knowledge:
            from insights_copilot.rag.knowledge import load_knowledge
            print("\nKnowledge base (chunk + embed)")
            kb = load_knowledge(conn)
            conn.commit()
            print(f"  {kb['documents']} documents, {kb['chunks']} chunks embedded")
        conn.execute("ANALYZE")
        conn.commit()

        ok = True
        print("\nRow counts (postgres vs csv)")
        with conn.cursor() as cur:
            for table in tables:
                cur.execute(f"SELECT COUNT(*) FROM tenant.{table}")
                got = cur.fetchone()[0]
                ok &= got == expected[table]
                print(f"  [{'OK ' if got == expected[table] else 'FAIL'}] tenant.{table:<24} {got:>6,}")

            print("\nReconciliation checks (expect 0)")
            for name, sql in (uc.tenant.get("checks") or {}).items():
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
