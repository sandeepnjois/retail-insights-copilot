"""
Create / migrate the `app` schema and seed personas, users, entitlements and KPI mappings.

Non-destructive by default: the app schema holds chat history, so migrations are applied
once (tracked in app.schema_migrations) and seeds are upserts that keep user customisations.

  uv run python scripts/load_app_data.py              # migrate + seed + verify
  uv run python scripts/load_app_data.py --demo       # also (re)create demo conversations
  uv run python scripts/load_app_data.py --reset --yes  # DROP app schema first (loses chats!)

Seed sources (single source of truth, nothing hard-coded here):
  db/app/seed/personas.yaml        personas, system prompts, driver/pinned KPIs, SOP access
  data/security/user_access.csv    users, persona assignment, store entitlements
  data/security/app_roles.csv      application roles (e.g. platform_admin), incl. admin-only users
  data/kpis/kpi_catalog.yaml       KPI definitions, SQL templates, thresholds
  db/app/seed/models.yaml          predictive models to register on first load (endpoints + personas)
  data/driver_trees/*.yaml         KPI driver trees (diagnosis blueprints); seed-owned ones follow the files
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import psycopg
import yaml
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from retail_insights_copilot.chat.repository import conversation_root_text
from retail_insights_copilot.config import settings
from retail_insights_copilot.db import BE_ROOT, REPO_ROOT, connect
from retail_insights_copilot.kpis import run_kpi_sql, to_psycopg

MIGRATIONS = sorted((BE_ROOT / "db" / "app").glob("[0-9][0-9][0-9]_*.sql"))
PERSONA_SEED = BE_ROOT / "db" / "app" / "seed" / "personas.yaml"
USERS_CSV = REPO_ROOT / "data" / "security" / "user_access.csv"
ROLES_CSV = REPO_ROOT / "data" / "security" / "app_roles.csv"
KPI_CATALOG = REPO_ROOT / "data" / "kpis" / "kpi_catalog.yaml"
MODEL_SEED = BE_ROOT / "db" / "app" / "seed" / "models.yaml"
TREE_DIR = REPO_ROOT / "data" / "driver_trees"

Q3_START, Q3_END = date(2026, 8, 2), date(2026, 10, 31)
DEMO_MODEL = "claude-sonnet-5-5"


# ------------------------------------------------------------------------------------
# Migrations
# ------------------------------------------------------------------------------------
def migrate(conn: psycopg.Connection, reset: bool) -> None:
    with conn.cursor() as cur:
        if reset:
            cur.execute("DROP SCHEMA IF EXISTS app CASCADE")
            print("Dropped schema app")
        cur.execute("CREATE SCHEMA IF NOT EXISTS app")
        cur.execute("""CREATE TABLE IF NOT EXISTS app.schema_migrations (
                         version varchar(100) PRIMARY KEY,
                         applied_at timestamptz NOT NULL DEFAULT now())""")
        cur.execute("SELECT version FROM app.schema_migrations")
        applied = {r[0] for r in cur.fetchall()}
        for m in MIGRATIONS:
            if m.name in applied:
                continue
            cur.execute(m.read_text())
            cur.execute("INSERT INTO app.schema_migrations (version) VALUES (%s)", (m.name,))
            print(f"Applied migration {m.name}")
    conn.commit()


# ------------------------------------------------------------------------------------
# Seed
# ------------------------------------------------------------------------------------
_TH = re.compile(r"(>=|<=|>|<)\s*(-?[\d.]+)")


def parse_thresholds(th: dict) -> tuple[float, float]:
    return float(_TH.search(str(th["green"])).group(2)), float(_TH.search(str(th["red"])).group(2))


def threshold_rows(kpi: dict) -> list[tuple[str | None, float, float]]:
    th = kpi["thresholds"]
    rows = []
    if "green" in th:
        rows.append((None, *parse_thresholds(th)))
    if "default" in th:
        rows.append((None, *parse_thresholds(th["default"])))
    for store_id, t in th.get("by_store", {}).items():
        rows.append((store_id, *parse_thresholds(t)))
    return rows


def seed(conn: psycopg.Connection) -> dict:
    ps = yaml.safe_load(PERSONA_SEED.read_text())
    catalog = yaml.safe_load(KPI_CATALOG.read_text())
    cur = conn.cursor(row_factory=dict_row)

    t = ps["tenant"]
    cur.execute("""INSERT INTO app.tenants (tenant_code, tenant_name, data_schema) VALUES (%s, %s, %s)
                   ON CONFLICT (tenant_code) DO UPDATE SET tenant_name = EXCLUDED.tenant_name,
                       data_schema = EXCLUDED.data_schema
                   RETURNING tenant_id""", (t["tenant_code"], t["tenant_name"], t["data_schema"]))
    tenant_id = cur.fetchone()["tenant_id"]

    # Personas
    persona_ids = {}
    for p in ps["personas"]:
        cur.execute("""
            INSERT INTO app.personas (tenant_id, persona_code, display_name, description, data_scope_level,
                                      review_cadence, guidance, starter_questions, knowledge_refs)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (tenant_id, persona_code) DO UPDATE SET
              display_name = EXCLUDED.display_name, description = EXCLUDED.description,
              data_scope_level = EXCLUDED.data_scope_level, review_cadence = EXCLUDED.review_cadence,
              guidance = EXCLUDED.guidance, starter_questions = EXCLUDED.starter_questions,
              knowledge_refs = EXCLUDED.knowledge_refs
            RETURNING persona_id""",
            (tenant_id, p["persona_code"], p["display_name"], p["description"].strip(),
             p["data_scope_level"], p["review_cadence"], (p.get("guidance") or "").strip(),
             Jsonb(p.get("starter_questions", [])), ps.get("sops", {}).get(p["persona_code"], [])))
        persona_ids[p["persona_code"]] = cur.fetchone()["persona_id"]

    # KPI definitions + thresholds
    kpi_ids = {}
    for k in catalog["kpis"]:
        cur.execute("""
            INSERT INTO app.kpi_definitions (tenant_id, kpi_code, kpi_name, description, formula, unit, direction,
                grain, evaluate_on, source_tables, sql_template, rollup_sql_template, companion_metrics,
                sop_refs, owner_persona_id, catalog_version)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (tenant_id, kpi_code) DO UPDATE SET
              kpi_name = EXCLUDED.kpi_name, description = EXCLUDED.description, formula = EXCLUDED.formula,
              unit = EXCLUDED.unit, direction = EXCLUDED.direction, grain = EXCLUDED.grain,
              evaluate_on = EXCLUDED.evaluate_on, source_tables = EXCLUDED.source_tables,
              sql_template = EXCLUDED.sql_template, rollup_sql_template = EXCLUDED.rollup_sql_template,
              companion_metrics = EXCLUDED.companion_metrics, sop_refs = EXCLUDED.sop_refs,
              owner_persona_id = EXCLUDED.owner_persona_id, catalog_version = EXCLUDED.catalog_version
            RETURNING kpi_id""",
            (tenant_id, k["id"], k["name"], k["description"].strip(), k["formula"], k["unit"], k["direction"],
             k["grain"], k.get("evaluate_on", "value"), k["source_tables"], k["sql"], k["rollup_sql"],
             Jsonb(k.get("companion_metrics", {})), k.get("sop_refs", []), persona_ids[k["persona"]],
             str(catalog["version"])))
        kid = kpi_ids[k["id"]] = cur.fetchone()["kpi_id"]
        cur.execute("DELETE FROM app.kpi_thresholds WHERE kpi_id = %s", (kid,))
        cur.executemany("INSERT INTO app.kpi_thresholds VALUES (%s, %s, %s, %s)",
                        [(kid, s, g, r) for s, g, r in threshold_rows(k)])

    # Persona -> KPI defaults (governed: rebuilt each run)
    for code, pid in persona_ids.items():
        cur.execute("DELETE FROM app.persona_kpis WHERE persona_id = %s", (pid,))
        primary = [k["id"] for k in catalog["kpis"] if k["persona"] == code]
        drivers = ps.get("driver_kpis", {}).get(code, [])
        pinned = set(ps.get("pinned_kpis", {}).get(code, []))
        cur.executemany("""INSERT INTO app.persona_kpis (persona_id, kpi_id, kpi_role, display_order, is_pinned)
                           VALUES (%s, %s, %s, %s, %s)""",
                        [(pid, kpi_ids[c], role, i + 1, c in pinned)
                         for i, (c, role) in enumerate([(c, "primary") for c in primary] +
                                                       [(c, "driver") for c in drivers])])

    # Users, persona assignment, store entitlements
    users = defaultdict(lambda: {"stores": []})
    with USERS_CSV.open() as f:
        for r in csv.DictReader(f):
            u = users[r["username"]]
            u.update({k: r[k] for k in ("display_name", "email", "persona", "employee_id",
                                        "district_id", "access_level")})
            u["stores"].append(r["store_id"])
    user_ids = {}
    for username, u in users.items():
        cur.execute("""
            INSERT INTO app.users (tenant_id, username, email, display_name, employee_id)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (tenant_id, username) DO UPDATE SET email = EXCLUDED.email,
              display_name = EXCLUDED.display_name, employee_id = EXCLUDED.employee_id
            RETURNING user_id""", (tenant_id, username, u["email"], u["display_name"], u["employee_id"]))
        uid = user_ids[username] = cur.fetchone()["user_id"]
        pid = persona_ids[u["persona"]]
        cur.execute("""INSERT INTO app.user_personas (user_id, persona_id, is_default, assigned_by)
                       VALUES (%s, %s, true, 'seed') ON CONFLICT DO NOTHING""", (uid, pid))
        cur.execute("DELETE FROM app.user_data_access WHERE user_id = %s AND store_id <> ALL(%s)",
                    (uid, u["stores"]))
        cur.executemany("""INSERT INTO app.user_data_access (user_id, store_id, district_id, access_level, granted_by)
                           VALUES (%s, %s, %s, %s, 'seed')
                           ON CONFLICT (user_id, store_id) DO UPDATE SET access_level = EXCLUDED.access_level""",
                        [(uid, s, u["district_id"], u["access_level"]) for s in u["stores"]])
        cur.execute("INSERT INTO app.user_preferences (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (uid,))

        # User KPIs from persona defaults; never overwrite user changes
        pinned = set(ps.get("pinned_kpis", {}).get(u["persona"], []))
        cur.execute("""
            INSERT INTO app.user_kpis (user_id, persona_id, kpi_id, kpi_role, display_order, is_pinned, source)
            SELECT %s, pk.persona_id, pk.kpi_id, pk.kpi_role, pk.display_order,
                   d.kpi_code = ANY(%s), 'persona_default'
            FROM app.persona_kpis pk JOIN app.kpi_definitions d USING (kpi_id)
            WHERE pk.persona_id = %s
            ON CONFLICT DO NOTHING""", (uid, list(pinned), pid))

    # Application roles. A user listed only here (an admin) gets an account but no persona or data access.
    with ROLES_CSV.open() as f:
        roles = list(csv.DictReader(f))
    for r in roles:
        cur.execute("""
            INSERT INTO app.users (tenant_id, username, email, display_name)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (tenant_id, username) DO UPDATE SET email = EXCLUDED.email, display_name = EXCLUDED.display_name
            RETURNING user_id""", (tenant_id, r["username"], r["email"], r["display_name"]))
        uid = user_ids.setdefault(r["username"], cur.fetchone()["user_id"])
        cur.execute("INSERT INTO app.user_roles (user_id, role) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (uid, r["role"]))
    cur.execute("""DELETE FROM app.user_roles ur USING app.users u WHERE u.user_id = ur.user_id
                   AND ur.granted_by = 'seed' AND (u.username, ur.role) NOT IN (SELECT * FROM unnest(%s::text[], %s::text[]))""",
                ([r["username"] for r in roles], [r["role"] for r in roles]))
    conn.commit()
    return {"tenant_id": tenant_id, "persona_ids": persona_ids, "user_ids": user_ids,
            "kpi_ids": kpi_ids, "personas_yaml": ps, "catalog": catalog, "data_schema": t["data_schema"]}


# ------------------------------------------------------------------------------------
# Predictive models (registry seed: only models not registered yet; the admin screen owns them after that)
# ------------------------------------------------------------------------------------
def _descriptor(url: str, headers: dict) -> dict:
    """The endpoint's ric-model/v1 descriptor. The local reference host may not be running yet (`make db` comes
    before `make up`), so for it the descriptor is read in-process instead."""
    import httpx

    try:
        r = httpx.get(url, headers=headers, timeout=10)
        r.raise_for_status()
        return r.json()
    except httpx.TransportError:
        host = f"http://127.0.0.1:{settings().model_host_port}"
        if not url.startswith(host + "/"):
            raise
        from fastapi.testclient import TestClient

        sys.path.insert(0, str(BE_ROOT))        # model_host is a sibling package of the app, not part of it
        from model_host.server import app as reference_host
        r = TestClient(reference_host).get(url.removeprefix(host), headers=headers)
        r.raise_for_status()
        return r.json()


def seed_models(conn: psycopg.Connection, tenant_id, persona_ids: dict) -> list[str]:
    from retail_insights_copilot.predictive.clients import auth_headers
    from retail_insights_copilot.predictive.contract import from_descriptor

    entries = (yaml.safe_load(MODEL_SEED.read_text()) or {}).get("models") or []
    host = f"http://127.0.0.1:{settings().model_host_port}"
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("SELECT model_key FROM app.models WHERE tenant_id = %s", (tenant_id,))
    have = {r["model_key"] for r in cur.fetchall()}
    added = []
    for e in entries:
        url = e["endpoint_url"].replace("{model_host}", host).rstrip("/")
        try:
            f = from_descriptor(_descriptor(url, auth_headers(e.get("auth_secret_ref"))))
        except Exception as ex:  # noqa: BLE001 - a model that can't be read is skipped, not fatal
            print(f"  ! model at {url} skipped ({type(ex).__name__}: {ex}); register it from the admin screen")
            continue
        if f["model_key"] in have:
            continue
        cur.execute("""
            INSERT INTO app.models (tenant_id, model_key, name, description, kind, protocol, endpoint_url,
                                    auth_secret_ref, input_schema, scope_input, examples, descriptor, model_version,
                                    enabled)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING model_id""",
            (tenant_id, f["model_key"], f["name"], f["description"], f["kind"], e.get("protocol", "ric-model/v1"),
             url, e.get("auth_secret_ref"), Jsonb(f["input_schema"]), f["scope_input"], f["examples"],
             Jsonb(f["descriptor"]), f["model_version"], bool(e.get("enabled"))))
        mid = cur.fetchone()["model_id"]
        for code in e.get("personas") or []:
            cur.execute("INSERT INTO app.model_personas (model_id, persona_id) VALUES (%s, %s)",
                        (mid, persona_ids[code]))
        cur.execute("INSERT INTO app.model_events (model_id, action, detail) VALUES (%s, 'registered', %s)",
                    (mid, Jsonb({"source": "seed", "endpoint_url": url, "personas": e.get("personas") or [],
                                 "enabled": bool(e.get("enabled")), "version": f["model_version"]})))
        added.append(f["model_key"])
    conn.commit()
    return added


# ------------------------------------------------------------------------------------
# KPI driver trees (diagnosis blueprints). New files are added, enabled and granted to the personas they name;
# a seed-owned tree follows its file (new version when it changes); a tree an admin edited is left alone.
# ------------------------------------------------------------------------------------
def seed_trees(conn: psycopg.Connection, tenant_id, persona_ids: dict) -> list[str]:
    from retail_insights_copilot.diagnostics.repository import check_tree_sql
    from retail_insights_copilot.diagnostics.tree import parse_tree, tree_definition

    cur = conn.cursor(row_factory=dict_row)
    cur.execute("""SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'tenant' AND c.relkind IN ('r', 'v')""")
    tables = {r["relname"] for r in cur.fetchall()}
    cur.execute("SELECT tree_id, tree_key, definition, origin FROM app.driver_trees WHERE tenant_id = %s", (tenant_id,))
    have = {r["tree_key"]: r for r in cur.fetchall()}
    changed = []
    for path in sorted(TREE_DIR.glob("*.yaml")):
        try:
            tree = parse_tree(yaml.safe_load(path.read_text()))
        except Exception as ex:  # noqa: BLE001 - one bad file must not stop the load
            print(f"  ! driver tree {path.name} skipped: {ex}")
            continue
        if problems := check_tree_sql(tree, tables):
            print(f"  ! driver tree {path.name} skipped: {problems[0]}")
            continue
        definition = tree_definition(tree)
        row = have.get(tree.key)
        if row is None:
            cur.execute("""
                INSERT INTO app.driver_trees (tenant_id, tree_key, name, description, kpi_codes, definition, version,
                                              origin, enabled)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'seed', true) RETURNING tree_id""",
                (tenant_id, tree.key, tree.name, tree.description, tree.kpis, Jsonb(definition), tree.version))
            tid = cur.fetchone()["tree_id"]
            for code in tree.personas:
                if code in persona_ids:
                    cur.execute("INSERT INTO app.driver_tree_personas (tree_id, persona_id) VALUES (%s, %s)",
                                (tid, persona_ids[code]))
            cur.execute("INSERT INTO app.driver_tree_events (tree_id, action, detail) VALUES (%s, 'seeded', %s)",
                        (tid, Jsonb({"file": path.name, "personas": tree.personas})))
            changed.append(f"{tree.key} (new)")
        elif row["origin"] == "seed" and row["definition"] != definition:
            cur.execute("""UPDATE app.driver_trees SET name = %s, description = %s, kpi_codes = %s, definition = %s,
                                  version = version + 1 WHERE tree_id = %s""",
                        (tree.name, tree.description, tree.kpis, Jsonb(definition), row["tree_id"]))
            cur.execute("INSERT INTO app.driver_tree_events (tree_id, action, detail) VALUES (%s, 'reseeded', %s)",
                        (row["tree_id"], Jsonb({"file": path.name})))
            changed.append(f"{tree.key} (updated)")
    conn.commit()
    return changed


# ------------------------------------------------------------------------------------
# Demo conversations (numbers computed live from tenant data)
# ------------------------------------------------------------------------------------
def demo_user(conn, username: str) -> tuple[dict, list[str]]:
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("""
        SELECT p.persona_code, p.persona_id, array_agg(DISTINCT a.store_id ORDER BY a.store_id) AS stores
        FROM app.users u JOIN app.user_personas up ON up.user_id = u.user_id AND up.is_default
        JOIN app.personas p ON p.persona_id = up.persona_id
        JOIN app.user_data_access a ON a.user_id = u.user_id
        WHERE u.username = %s GROUP BY 1, 2""", (username,))
    u = cur.fetchone()
    return u, u["stores"]


def text(t: str) -> dict:
    return {"type": "text", "text": t}


class Thread:
    """Tiny helper that writes a conversation the way the chat service will."""

    def __init__(self, conn, ctx, username: str, title: str, started: datetime):
        self.conn, self.ctx, self.t = conn, ctx, started
        self.cur = conn.cursor(row_factory=dict_row)
        self.u, self.stores = demo_user(conn, username)
        self.user_id = ctx["user_ids"][username]
        self.cur.execute("""
            INSERT INTO app.conversations (tenant_id, user_id, persona_id, title, title_source, model, metadata, created_at)
            VALUES (%s, %s, %s, %s, 'auto', %s, %s, %s) RETURNING conversation_id""",
            (ctx["tenant_id"], self.user_id, self.u["persona_id"], title, DEMO_MODEL,
             Jsonb({"seed": "demo", "client": "web"}), started))
        self.id = self.cur.fetchone()["conversation_id"]
        self.root = self.add(None, "system", [text(conversation_root_text(self.u["persona_code"]))],
                             metadata={"persona_code": self.u["persona_code"], "data_scope": self.stores})

    def add(self, parent, role, content, seconds=0, tool_calls=(), metadata=None, **gen):
        self.t += timedelta(seconds=seconds)
        self.cur.execute("""
            INSERT INTO app.messages (conversation_id, parent_message_id, role, content, model, stop_reason,
                                      input_tokens, output_tokens, latency_ms, metadata, created_at, completed_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING message_id""",
            (self.id, parent, role, Jsonb(content), gen.get("model"), gen.get("stop_reason"),
             gen.get("input_tokens"), gen.get("output_tokens"), gen.get("latency_ms"),
             Jsonb(metadata or {}), self.t, self.t))
        mid = self.cur.fetchone()["message_id"]
        for tc in tool_calls:
            self.cur.execute("""
                INSERT INTO app.tool_calls (message_id, tool_use_id, tool_name, input, output, status, sql_text,
                                            row_count, data_scope, duration_ms, created_at)
                VALUES (%s, %s, %s, %s, %s, 'success', %s, %s, %s, %s, %s)""",
                (mid, tc["id"], tc["name"], Jsonb(tc["input"]), Jsonb(tc["output"]), tc.get("sql"),
                 len(tc["output"]), self.stores, tc.get("ms", 40), self.t))
        return mid

    def assistant(self, parent, blocks, seconds, tool_calls=(), out_tokens=380):
        return self.add(parent, "assistant", blocks, seconds, tool_calls, model=DEMO_MODEL,
                        stop_reason="end_turn", input_tokens=2400 + 600 * len(tool_calls),
                        output_tokens=out_tokens, latency_ms=seconds * 1000)

    def feedback(self, message_id, rating, reasons, comment=None):
        self.cur.execute("INSERT INTO app.message_feedback (message_id, user_id, rating, reasons, comment) "
                         "VALUES (%s, %s, %s, %s, %s)", (message_id, self.user_id, rating, reasons, comment))


def jsonable(rows):
    return [{k: (float(v) if hasattr(v, "as_integer_ratio") and not isinstance(v, int) else
                 v.isoformat() if isinstance(v, date) else v) for k, v in r.items()} for r in rows]


def tool(tid, name, inp, rows, sql_text=None):
    rows = jsonable(rows)
    use = {"type": "tool_use", "id": tid, "name": name, "input": inp}
    res = {"type": "tool_result", "tool_use_id": tid, "is_error": False,
           "content": [{"type": "json", "json": rows}]}
    return [use, res], {"id": tid, "name": name, "input": inp, "output": rows, "sql": sql_text}


def q(conn, ctx, sql_text, params=None):
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(f"SET LOCAL search_path = {ctx['data_schema']}")
    cur.execute(sql_text, params or {})
    rows = cur.fetchall()
    cur.execute("RESET search_path")
    return rows


def kpi(conn, ctx, code, stores):
    d = next(k for k in ctx["catalog"]["kpis"] if k["id"] == code)
    return run_kpi_sql(conn, d["sql"], ctx["data_schema"], Q3_START, Q3_END, stores), d


WEEKLY_VS_PLAN = """
    SELECT a.store_id, a.fiscal_week, ROUND(SUM(a.ns), 0) AS net_sales, ROUND(SUM(p.net_sales_plan), 0) AS plan,
           ROUND(100.0 * SUM(a.ns) / SUM(p.net_sales_plan), 1) AS pct_of_plan
    FROM (SELECT store_id, fiscal_week, SUM(net_sales) ns FROM fact_store_daily GROUP BY 1, 2) a
    JOIN fact_sales_plan p USING (store_id, fiscal_week)
    WHERE a.store_id = ANY(%(stores)s) GROUP BY 1, 2 ORDER BY 1, 2"""


def demo(conn, ctx) -> None:
    cur = conn.cursor()
    cur.execute("DELETE FROM app.conversations WHERE metadata->>'seed' = 'demo'")
    base = datetime(2026, 11, 3, 8, 5, tzinfo=timezone(timedelta(hours=-8)))

    # ---- 1. Daniel (S101): regenerate branch + follow-up -------------------------------
    th = Thread(conn, ctx, "daniel.okafor", "Q3 sales vs plan and what drove the miss", base)
    u1 = th.add(th.root, "user", [text("How did my store do against plan last quarter?")], seconds=2)
    a1 = th.assistant(u1, [text("Your store finished the quarter below plan. Sales were softer than "
                                "expected in late summer, but recovered into October.")], 6, out_tokens=40)
    th.feedback(a1, -1, ["not_grounded", "too_vague"], "No numbers?")

    rows, d = kpi(conn, ctx, "SM_01", th.stores)
    r = rows[0]
    weekly = q(conn, ctx, WEEKLY_VS_PLAN, {"stores": th.stores})
    worst = sorted(weekly, key=lambda w: w["pct_of_plan"])[:3]
    blocks, tc = tool("toolu_01", "run_kpi", {"kpi_code": "SM_01", "start_date": str(Q3_START),
                                              "end_date": str(Q3_END)}, rows, to_psycopg(d["sql"]))
    blocks2, tc2 = tool("toolu_02", "run_sql", {"purpose": "weekly net sales vs plan"}, weekly, WEEKLY_VS_PLAN)
    gap = float(r["net_sales_plan"] - r["net_sales"])
    wk_gap = {w["fiscal_week"]: float(w["plan"] - w["net_sales"]) for w in weekly}
    wk_pct = {w["fiscal_week"]: w["pct_of_plan"] for w in weekly}
    kestrel_share = round(100 * sum(wk_gap[w] for w in (30, 31, 32)) / gap)
    october = ", ".join(f"wk {w} {wk_pct[w]}%" for w in range(36, 40))
    weeks_txt = ", ".join(f"wk {w['fiscal_week']} ({w['pct_of_plan']}%)" for w in sorted(worst, key=lambda w: w['fiscal_week']))
    a2 = th.assistant(u1, blocks + blocks2 + [text(
        f"**S101 finished FY26 Q3 at {r['value']}% of plan.** That's **RED** against the ≥ 100% standard.\n\n"
        f"- Net sales **${float(r['net_sales']):,.0f}** vs plan **${float(r['net_sales_plan']):,.0f}** "
        f"(−${gap:,.0f}).\n"
        f"- Your weakest weeks were {weeks_txt}. Weeks 30-32 alone account for **{kestrel_share}% of the gap**.\n"
        f"- Week 27 was a separate miss ({wk_pct[27]}%), at the start of the quarter.\n"
        f"- October was mixed ({october}), with the last two weeks above plan.\n\n"
        "Want me to break the weak weeks down into traffic, conversion and basket size?")],
        9, tool_calls=[tc, tc2], out_tokens=210)
    th.feedback(a2, 1, ["helpful"])

    u2 = th.add(a2, "user", [text("Yes. What drove the miss in late August and early September?")], seconds=40)
    fw = q(conn, ctx, """
        SELECT i.fiscal_week, ROUND(100.0 * SUM(days_out_of_stock) / (COUNT(*) * 7), 1) AS footwear_oos_pct,
               SUM(units_received) AS units_received, SUM(on_order_units) AS on_order_units
        FROM fact_inventory_weekly i JOIN dim_product p USING (sku)
        WHERE i.store_id = ANY(%(stores)s) AND p.category = 'Footwear' AND i.fiscal_week BETWEEN 28 AND 34
        GROUP BY 1 ORDER BY 1""", {"stores": th.stores})
    conv = q(conn, ctx, """
        SELECT fiscal_week, ROUND(100.0 * SUM(transaction_count) / SUM(foot_traffic), 1) AS conversion_pct,
               SUM(foot_traffic) AS traffic
        FROM fact_store_daily WHERE store_id = ANY(%(stores)s) AND fiscal_week BETWEEN 28 AND 34
        GROUP BY 1 ORDER BY 1""", {"stores": th.stores})
    disc = q(conn, ctx, """
        SELECT CASE WHEN s.fiscal_week BETWEEN 33 AND 36 THEN 'wk 33-36' ELSE 'other non-promo weeks' END AS period,
               ROUND(100.0 * SUM(discount_amount) / SUM(gross_sales), 1) AS discount_rate_pct
        FROM fact_sales_weekly s JOIN dim_product p USING (sku)
        WHERE s.store_id = ANY(%(stores)s) AND p.category = 'Footwear' AND s.fiscal_week NOT IN (37, 38)
        GROUP BY 1 ORDER BY 1 DESC""", {"stores": th.stores})
    peak = max(fw, key=lambda x: x["footwear_oos_pct"])
    conv_peak_low = min(conv, key=lambda x: x["conversion_pct"])
    conv_typ = max(conv, key=lambda x: x["conversion_pct"])
    d_promo = next(x for x in disc if x["period"] == "wk 33-36")["discount_rate_pct"]
    d_base = next(x for x in disc if x["period"] != "wk 33-36")["discount_rate_pct"]
    b1, t1 = tool("toolu_03", "run_sql", {"purpose": "footwear out-of-stock and receipts by week"}, fw)
    b2, t2 = tool("toolu_04", "run_sql", {"purpose": "traffic and conversion by week"}, conv)
    b3, t3 = tool("toolu_05", "run_sql", {"purpose": "footwear discount rate"}, disc)
    b4, t4 = tool("toolu_06", "search_sops", {"query": "vendor delay out of stock recovery discount"},
                  [{"sop_id": "SOP-SM-001", "section": "5.4", "title": "Vendor or DC supply disruption"},
                   {"sop_id": "SOP-DM-002", "section": "5.3", "title": "Discount authority matrix"}])
    th.assistant(u2, b1 + b2 + b3 + b4 + [
        text(
            "**It was a footwear supply problem first, then a margin problem.**\n\n"
            f"1. **Kestrel delivery delay → footwear stock-outs.** Footwear OOS peaked at "
            f"**{peak['footwear_oos_pct']}% in wk {peak['fiscal_week']}**, against a 15% category red line. "
            "Receipts nearly stopped while orders piled up as open on-order.\n"
            f"2. **Conversion dipped, but traffic held.** Conversion fell to **{conv_peak_low['conversion_pct']}% in "
            f"wk {conv_peak_low['fiscal_week']}**, versus **{conv_typ['conversion_pct']}%** at best in the same "
            "window. Customers came in and couldn't find their size, so this was a lost-sales problem, not a demand "
            "problem.\n"
            f"3. **Recovery discounts cost margin.** Footwear discount rate was **{d_promo}% in wk 33-36**, versus "
            f"**{d_base}%** in other non-promo weeks. That is above the 7% red line.\n\n"
            "**What the standards say**\n"
            "- During a supply disruption, consolidate the size run onto one fixture, redirect customers to "
            "substitutes, and offer ship-to-home. Log each one as a `SAVE` (SOP-SM-001 §5.4).\n"
            "- Discounts are *not* a recovery tool. A blanket offer counts as a local markdown event and needs "
            "DM approval (SOP-SM-001 §5.4.5, SOP-DM-002 §5.3).\n\n"
            "**Suggested actions this week:** take the discount pattern to your next WBR with Laura, along with the "
            "lost-sales estimate, and agree a substitution and ship-to-home playbook for the next vendor delay."),
        {"type": "citation", "source": "SOP-SM-001", "section": "5.4",
         "quote": "Price adjustments are not a recovery tool."},
        {"type": "citation", "source": "SOP-DM-002", "section": "5.3",
         "quote": "A blanket service-recovery offer ... is treated as a local markdown event and needs DM approval"},
    ], 14, tool_calls=[t1, t2, t3, t4], out_tokens=420)

    # ---- 2. Priya (S103): edited user message -> two branches from the root ------------
    th = Thread(conn, ctx, "priya.raman", "SPLH trend and the week 34 schedule change", base + timedelta(hours=2))
    u_old = th.add(th.root, "user", [text("are we overstaffed")], seconds=3)
    th.assistant(u_old, [text("Do you mean this week, or across the quarter? I can compare scheduled hours "
                              "with traffic either way.")], 4, out_tokens=35)
    u_new = th.add(th.root, "user", [text("How did my sales per labor hour trend by week this quarter, and did "
                                          "the schedule change in week 34 help?")], seconds=30)
    splh = q(conn, ctx, """
        SELECT fiscal_week, ROUND(SUM(net_sales) / SUM(actual_labor_hours), 0) AS splh,
               ROUND(100.0 * SUM(labor_cost) / SUM(net_sales), 1) AS labor_pct
        FROM fact_store_daily WHERE store_id = ANY(%(stores)s) GROUP BY 1 ORDER BY 1""", {"stores": th.stores})
    pre = [x for x in splh if x["fiscal_week"] <= 33]
    post = [x for x in splh if x["fiscal_week"] >= 34]
    avg = lambda xs, k: round(sum(float(x[k]) for x in xs) / len(xs), 1)  # noqa: E731
    b, tcall = tool("toolu_01", "run_sql", {"purpose": "weekly SPLH and labor %"}, splh)
    th.assistant(u_new, b + [text(
        f"**Yes, the week 34 schedule rebuild worked.** SPLH averaged **${avg(pre, 'splh'):.0f}** in wk 27-33 and "
        f"**${avg(post, 'splh'):.0f}** in wk 34-39, against your $195 target.\n\n"
        f"- Labor cost went from **{avg(pre, 'labor_pct')}%** to **{avg(post, 'labor_pct')}%** of sales "
        "(district standard ≤ 10.5%).\n"
        "- The cause before wk 34 was flat weekday scheduling. Mon-Thu traffic is about 20-25% below the "
        "weekend, so a flat schedule leaves too many people on the floor midweek (SOP-SM-002 §4.2.3).\n"
        f"- {sum(float(x['splh']) < 195 for x in post)} of {len(post)} weeks since the change were still below the "
        "$195 green line. Next lever: VTO when 1 pm traffic runs more than 15% below forecast (SOP-SM-002 §4.3).")],
        10, tool_calls=[tcall], out_tokens=260)

    # ---- 3. Laura (DM): district view --------------------------------------------------
    th = Thread(conn, ctx, "laura.mitchell", "Which stores need attention after Q3", base + timedelta(days=1))
    u = th.add(th.root, "user", [text("Which of my stores need attention coming out of Q3?")], seconds=2)
    sales, d1 = kpi(conn, ctx, "DM_01", th.stores)
    shrink, d3 = kpi(conn, ctx, "DM_03", th.stores)
    labor, d4 = kpi(conn, ctx, "DM_04", th.stores)
    turn, d5 = kpi(conn, ctx, "DM_05", th.stores)
    roll = run_kpi_sql(conn, d1["rollup_sql"], ctx["data_schema"], Q3_START, Q3_END)[0]
    blocks, calls = [], []
    for i, (code, rows_, d_) in enumerate([("DM_01", sales, d1), ("DM_03", shrink, d3),
                                           ("DM_04", labor, d4), ("DM_05", turn, d5)], 1):
        b, c = tool(f"toolu_0{i}", "run_kpi", {"kpi_code": code, "start_date": str(Q3_START),
                                               "end_date": str(Q3_END)}, rows_, to_psycopg(d_["sql"]))
        blocks += b
        calls.append(c)
    by = lambda rows_: {x["store_id"]: x["value"] for x in rows_}  # noqa: E731
    s, sh, lb, tn = by(sales), by(shrink), by(labor), by(turn)
    w101 = {w["fiscal_week"]: float(w["plan"] - w["net_sales"]) for w in q(conn, ctx, WEEKLY_VS_PLAN, {"stores": ["S101"]})}
    s101_share = round(100 * sum(w101[w] for w in (30, 31, 32)) / sum(w101.values()))
    th.assistant(u, blocks + [text(
        f"**The district closed Q3 at {roll['value']}% of plan, with {roll['stores_at_plan']} of "
        f"{roll['store_count']} stores at plan.** Here's where I'd spend your time:\n\n"
        "| Store | Sales vs plan | Shrink | Labor % | Turnover | Tier (SOP-DM-001 §5) |\n|---|---|---|---|---|---|\n"
        f"| S104 Everett | {s['S104']}% | **{sh['S104']}%** | {lb['S104']}% | **{tn['S104']:.0f}%** | **3 - Intervention** |\n"
        f"| S101 Seattle | {s['S101']}% | {sh['S101']}% | {lb['S101']}% | {tn['S101']:.0f}% | 3 - Intervention (sales < 97%) |\n"
        f"| S103 Tacoma | {s['S103']}% | {sh['S103']}% | **{lb['S103']}%** | {tn['S103']:.0f}% | 3 - Intervention (sales < 97%) |\n"
        f"| S102 Bellevue | {s['S102']}% | {sh['S102']}% | {lb['S102']}% | {tn['S102']:.0f}% | 1 - On Track |\n\n"
        "1. **S104 Everett is the priority.** Shrink is above the 2.0% red line, so an LP store audit is due "
        "within 10 business days (SOP-DM-002 §4.3). Turnover is above 90%, which is a people-risk flag "
        "(SOP-DM-001 §6). Shrink above 2.0% and Tier 3 status both require escalation to the RVP (SOP-DM-001 §8).\n"
        f"2. **S101 Seattle:** about {s101_share}% of the gap falls in wk 30-32, the Kestrel stock-out window. "
        "Assess Daniel on recovery execution (SOP-DM-001 §7). There was also unplanned footwear discounting in "
        "wk 33-36 that needs a conversation.\n"
        "3. **S103 Tacoma:** labor was the issue, and it has already improved since the wk 34 schedule rebuild. "
        "Keep watching it.\n"
        "4. **S102 Bellevue:** your benchmark. Use its practices with the other stores.\n\n"
        "Note: tiers use full-quarter results. The SOP uses a rolling 4 weeks, so I can recompute on that basis if "
        "you want.")], 16, tool_calls=calls, out_tokens=520)
    conn.commit()


# ------------------------------------------------------------------------------------
# Verify
# ------------------------------------------------------------------------------------
def verify(conn, ctx) -> bool:
    ok = True
    cur = conn.cursor(row_factory=dict_row)
    print("\nRow counts")
    for t in ["tenants", "personas", "users", "user_personas", "user_data_access", "user_preferences", "user_roles",
              "kpi_definitions", "kpi_thresholds", "persona_kpis", "user_kpis",
              "conversations", "messages", "tool_calls", "message_feedback"]:
        cur.execute(f"SELECT COUNT(*) n FROM app.{t}")
        print(f"  app.{t:<20} {cur.fetchone()['n']:>4}")

    print("\nUsers -> persona -> stores -> KPIs")
    cur.execute("""
        SELECT u.username, p.persona_code,
               (SELECT string_agg(store_id, ',' ORDER BY store_id) FROM app.user_data_access a WHERE a.user_id = u.user_id) stores,
               string_agg(d.kpi_code || CASE WHEN uk.kpi_role = 'driver' THEN '(d)' ELSE '' END
                          || CASE WHEN uk.is_pinned THEN '*' ELSE '' END, ' ' ORDER BY uk.display_order) kpis
        FROM app.users u JOIN app.user_personas up USING (user_id) JOIN app.personas p USING (persona_id)
        JOIN app.user_kpis uk ON uk.user_id = u.user_id AND uk.persona_id = p.persona_id
        JOIN app.kpi_definitions d ON d.kpi_id = uk.kpi_id
        GROUP BY u.user_id, u.username, p.persona_code ORDER BY p.persona_code DESC, u.username""")
    for r in cur.fetchall():
        print(f"  {r['username']:<15} {r['persona_code']:<17} [{r['stores']}]  {r['kpis']}")
    print("  (d) = driver KPI, * = pinned")

    print("\nApplication roles")
    cur.execute("""SELECT u.username, ur.role, (SELECT count(*) FROM app.user_personas up WHERE up.user_id = u.user_id) personas
                   FROM app.user_roles ur JOIN app.users u USING (user_id) ORDER BY u.username""")
    for r in cur.fetchall():
        print(f"  {r['username']:<15} {r['role']:<17} personas={r['personas']}")

    print("\nPer-user scorecard, FY26 Q3 (KPI SQL from app.kpi_definitions -> tenant data, scoped to user's stores)")
    cur.execute("""SELECT DISTINCT username, user_id, kpi_code, kpi_name, kpi_id, display_order
                   FROM app.v_user_kpi_targets WHERE kpi_role = 'primary' ORDER BY username, display_order""")
    targets = cur.fetchall()
    cur.execute("SELECT user_id, array_agg(store_id ORDER BY store_id) s FROM app.user_data_access GROUP BY 1")
    scope = {r["user_id"]: r["s"] for r in cur.fetchall()}
    cur.execute("SELECT kpi_id, sql_template, evaluate_on FROM app.kpi_definitions")
    defs = {r["kpi_id"]: r for r in cur.fetchall()}
    current = None
    for t in targets:
        if t["username"] != current:
            current = t["username"]
            print(f"  {current}")
        d = defs[t["kpi_id"]]
        try:
            rows = run_kpi_sql(conn, d["sql_template"], ctx["data_schema"], Q3_START, Q3_END, scope[t["user_id"]])
        except psycopg.Error as e:
            conn.rollback()
            ok = False
            print(f"    {t['kpi_code']} FAILED: {e}")
            continue
        cells = []
        for r in rows:
            cur.execute("SELECT app.kpi_status(%s, %s, %s) s", (t["kpi_id"], r["store_id"], r[d["evaluate_on"]]))
            cells.append(f"{r['store_id']}={r['value']} {cur.fetchone()['s']}")
        print(f"    {t['kpi_code']} {t['kpi_name']:<32} " + " | ".join(cells))

    cur.execute("SELECT conversation_id, username, title, message_count FROM app.v_conversation_list ORDER BY created_at")
    convs = cur.fetchall()
    if convs:
        print("\nDemo conversations (active branch via app.get_thread)")
        for c in convs:
            print(f"  [{c['username']}] {c['title']}  ({c['message_count']} msgs incl. branches)")
            cur.execute("SELECT * FROM app.get_thread(%s)", (c["conversation_id"],))
            for m in cur.fetchall():
                first = next((b["text"] for b in m["content"] if b["type"] == "text"), "")
                tools = [b["name"] for b in m["content"] if b["type"] == "tool_use"]
                nav = f" <{m['sibling_index']}/{m['sibling_count']}>" if m["sibling_count"] > 1 else ""
                snippet = first.replace("\n", " ")[:78]
                print(f"    {m['depth']} {m['role']:<9}{nav:<7} {('tools=' + ','.join(tools) + ' ') if tools else ''}{snippet}")

    print("\nConstraint tests (each must be rejected)")
    tests = {
        "assistant reply to an assistant message": """
            INSERT INTO app.messages (conversation_id, parent_message_id, role, content)
            SELECT conversation_id, message_id, 'assistant', '[{"type":"text","text":"x"}]'
            FROM app.messages WHERE role = 'assistant' LIMIT 1""",
        "second root (system) message in a conversation": """
            INSERT INTO app.messages (conversation_id, role, content)
            SELECT conversation_id, 'system', '[{"type":"text","text":"x"}]' FROM app.conversations LIMIT 1""",
        "conversation under a persona the user doesn't hold": """
            INSERT INTO app.conversations (tenant_id, user_id, persona_id)
            SELECT u.tenant_id, u.user_id, p.persona_id FROM app.users u, app.personas p
            WHERE u.username = 'daniel.okafor' AND p.persona_code = 'district_manager'""",
        "parent message from a different conversation": """
            INSERT INTO app.messages (conversation_id, parent_message_id, role, content)
            SELECT c.conversation_id, m.message_id, 'user', '[{"type":"text","text":"x"}]'
            FROM app.conversations c, app.messages m
            WHERE m.conversation_id <> c.conversation_id AND m.role = 'assistant' LIMIT 1""",
        "complete message with empty content": """
            INSERT INTO app.messages (conversation_id, parent_message_id, role, content, status)
            SELECT conversation_id, message_id, 'user', '[]', 'complete'
            FROM app.messages WHERE role = 'assistant' LIMIT 1""",
    }
    if convs:
        for name, sql_text in tests.items():
            try:
                with conn.transaction():
                    cur.execute(sql_text)
                    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    raise RuntimeError("accepted")
            except psycopg.Error as e:
                print(f"  [OK ] rejected: {name:<50} ({type(e).__name__})")
            except RuntimeError:
                ok = False
                print(f"  [FAIL] accepted: {name}")
    else:
        print("  (skipped - run with --demo to have messages to test against)")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="drop the app schema first (destroys chat history)")
    ap.add_argument("--yes", action="store_true", help="confirm --reset")
    ap.add_argument("--demo", action="store_true", help="(re)create demo conversations")
    args = ap.parse_args()
    if args.reset and not args.yes:
        print("--reset drops all chat history; re-run with --reset --yes to confirm.")
        return 2
    with connect() as conn:
        migrate(conn, args.reset)
        ctx = seed(conn)
        print("Seeded tenant, personas, users, entitlements, KPI definitions and mappings")
        if added := seed_models(conn, ctx["tenant_id"], ctx["persona_ids"]):
            print(f"Registered predictive models: {', '.join(added)}")
        if trees := seed_trees(conn, ctx["tenant_id"], ctx["persona_ids"]):
            print(f"Driver trees: {', '.join(trees)}")
        if args.demo:
            demo(conn, ctx)
            print("Created demo conversations")
        return 0 if verify(conn, ctx) else 1


if __name__ == "__main__":
    sys.exit(main())
