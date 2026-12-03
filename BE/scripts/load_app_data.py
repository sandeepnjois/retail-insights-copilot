"""
Create / migrate the `app` schema and seed personas, users, entitlements and KPI mappings.

Non-destructive by default: the app schema holds chat history, so migrations are applied
once (tracked in app.schema_migrations) and seeds are upserts that keep user customisations.

  uv run python scripts/load_app_data.py              # migrate + seed + verify
  uv run python scripts/load_app_data.py --demo       # also (re)create demo conversations
  uv run python scripts/load_app_data.py --reset --yes  # DROP app schema first (loses chats!)

Seed sources, all in the active use-case pack (usecases/<USECASE>/; nothing domain-specific is hard-coded here):
  seed/personas.yaml               tenant, personas, driver/pinned KPIs, knowledge access
  security/user_access.csv         users, persona assignment, data entitlements (one row per scope unit:
                                   scope_id, scope_group, access_level)
  security/app_roles.csv           application roles (e.g. platform_admin), incl. admin-only users
  kpis/kpi_catalog.yaml            KPI definitions, SQL templates, thresholds (default + by_scope overrides)
  seed/models.yaml                 predictive models to register on first load (endpoints + personas)
  driver_trees/*.yaml              KPI driver trees (diagnosis blueprints); seed-owned ones follow the files
  seed/demo.py                     optional: demo conversations, `demo(conn, ctx)` (--demo)
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import re
import sys
from collections import defaultdict

import psycopg
import yaml
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from insights_copilot.config import settings
from insights_copilot.db import BE_ROOT, connect
from insights_copilot.kpis import run_kpi_sql
from insights_copilot.usecase import usecase

UC = usecase()
COLS = UC.app_columns                  # the app schema's names for its scope columns
MIGRATIONS = sorted((BE_ROOT / "db" / "app").glob("[0-9][0-9][0-9]_*.sql"))
PERSONA_SEED = UC.file("seed", "personas.yaml")
USERS_CSV = UC.file("security", "user_access.csv")
ROLES_CSV = UC.file("security", "app_roles.csv")
KPI_CATALOG = UC.file("kpis", "kpi_catalog.yaml")
MODEL_SEED = UC.file("seed", "models.yaml")
TREE_DIR = UC.file("driver_trees")
DEMO = UC.file("seed", "demo.py")
DATA_START, DATA_END = UC.period.start_date, UC.period.end_date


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
    for scope_id, t in th.get("by_scope", {}).items():
        rows.append((str(scope_id), *parse_thresholds(t)))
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
             Jsonb(p.get("starter_questions", [])), (ps.get("knowledge") or {}).get(p["persona_code"], [])))
        persona_ids[p["persona_code"]] = cur.fetchone()["persona_id"]

    # KPI definitions + thresholds
    kpi_ids = {}
    for k in catalog["kpis"]:
        cur.execute(f"""
            INSERT INTO app.kpi_definitions (tenant_id, kpi_code, kpi_name, description, formula, unit, direction,
                grain, evaluate_on, source_tables, sql_template, rollup_sql_template, companion_metrics,
                {COLS.knowledge_refs}, owner_persona_id, catalog_version)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (tenant_id, kpi_code) DO UPDATE SET
              kpi_name = EXCLUDED.kpi_name, description = EXCLUDED.description, formula = EXCLUDED.formula,
              unit = EXCLUDED.unit, direction = EXCLUDED.direction, grain = EXCLUDED.grain,
              evaluate_on = EXCLUDED.evaluate_on, source_tables = EXCLUDED.source_tables,
              sql_template = EXCLUDED.sql_template, rollup_sql_template = EXCLUDED.rollup_sql_template,
              companion_metrics = EXCLUDED.companion_metrics, {COLS.knowledge_refs} = EXCLUDED.{COLS.knowledge_refs},
              owner_persona_id = EXCLUDED.owner_persona_id, catalog_version = EXCLUDED.catalog_version
            RETURNING kpi_id""",
            (tenant_id, k["id"], k["name"], k["description"].strip(), k["formula"], k["unit"], k["direction"],
             k["grain"], k.get("evaluate_on", "value"), k["source_tables"], k["sql"], k["rollup_sql"],
             Jsonb(k.get("companion_metrics", {})), k.get("knowledge_refs", []), persona_ids[k["persona"]],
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

    # Users, persona assignment, data entitlements (one CSV row per scope unit)
    users = defaultdict(lambda: {"scope": []})
    with USERS_CSV.open() as f:
        for r in csv.DictReader(f):
            u = users[r["username"]]
            u.update({k: r.get(k) or None for k in ("display_name", "email", "persona", "employee_id",
                                                    "scope_group", "access_level")})
            u["scope"].append(r["scope_id"])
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
        cur.execute(f"DELETE FROM app.user_data_access WHERE user_id = %s AND {COLS.scope} <> ALL(%s)",
                    (uid, u["scope"]))
        cur.executemany(f"""INSERT INTO app.user_data_access (user_id, {COLS.scope}, {COLS.group}, access_level,
                                                               granted_by)
                            VALUES (%s, %s, %s, %s, 'seed')
                            ON CONFLICT (user_id, {COLS.scope}) DO UPDATE SET access_level = EXCLUDED.access_level""",
                        [(uid, s, u["scope_group"], u["access_level"]) for s in u["scope"]])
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
    from insights_copilot.predictive.clients import auth_headers
    from insights_copilot.predictive.contract import from_descriptor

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
    from insights_copilot.diagnostics.repository import check_tree_sql
    from insights_copilot.diagnostics.tree import parse_tree, tree_definition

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
def verify(conn, ctx) -> bool:
    ok = True
    cur = conn.cursor(row_factory=dict_row)
    print("\nRow counts")
    for t in ["tenants", "personas", "users", "user_personas", "user_data_access", "user_preferences", "user_roles",
              "kpi_definitions", "kpi_thresholds", "persona_kpis", "user_kpis",
              "conversations", "messages", "tool_calls", "message_feedback"]:
        cur.execute(f"SELECT COUNT(*) n FROM app.{t}")
        print(f"  app.{t:<20} {cur.fetchone()['n']:>4}")

    print("\nUsers -> persona -> scope -> KPIs")
    cur.execute(f"""
        SELECT u.username, p.persona_code,
               (SELECT string_agg({COLS.scope}::text, ',' ORDER BY {COLS.scope}) FROM app.user_data_access a
                WHERE a.user_id = u.user_id) scope,
               string_agg(d.kpi_code || CASE WHEN uk.kpi_role = 'driver' THEN '(d)' ELSE '' END
                          || CASE WHEN uk.is_pinned THEN '*' ELSE '' END, ' ' ORDER BY uk.display_order) kpis
        FROM app.users u JOIN app.user_personas up USING (user_id) JOIN app.personas p USING (persona_id)
        JOIN app.user_kpis uk ON uk.user_id = u.user_id AND uk.persona_id = p.persona_id
        JOIN app.kpi_definitions d ON d.kpi_id = uk.kpi_id
        GROUP BY u.user_id, u.username, p.persona_code ORDER BY p.persona_code DESC, u.username""")
    for r in cur.fetchall():
        print(f"  {r['username']:<15} {r['persona_code']:<17} [{r['scope']}]  {r['kpis']}")
    print("  (d) = driver KPI, * = pinned")

    print("\nApplication roles")
    cur.execute("""SELECT u.username, ur.role, (SELECT count(*) FROM app.user_personas up WHERE up.user_id = u.user_id) personas
                   FROM app.user_roles ur JOIN app.users u USING (user_id) ORDER BY u.username""")
    for r in cur.fetchall():
        print(f"  {r['username']:<15} {r['role']:<17} personas={r['personas']}")

    print(f"\nPer-user scorecard, {DATA_START} to {DATA_END} (KPI SQL from app.kpi_definitions -> tenant data, "
          "scoped to the user's data access)")
    cur.execute("""SELECT DISTINCT username, user_id, kpi_code, kpi_name, kpi_id, display_order
                   FROM app.v_user_kpi_targets WHERE kpi_role = 'primary' ORDER BY username, display_order""")
    targets = cur.fetchall()
    cur.execute(f"SELECT user_id, array_agg({COLS.scope}::text ORDER BY {COLS.scope}) s FROM app.user_data_access "
                "GROUP BY 1")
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
            rows = run_kpi_sql(conn, d["sql_template"], ctx["data_schema"], DATA_START, DATA_END,
                               scope[t["user_id"]], UC.scope.id)
        except psycopg.Error as e:
            conn.rollback()
            ok = False
            print(f"    {t['kpi_code']} FAILED: {e}")
            continue
        cells = []
        for r in rows:
            sid = r.get(UC.scope.id)
            cur.execute("SELECT app.kpi_status(%s, %s, %s) s", (t["kpi_id"], sid, r[d["evaluate_on"]]))
            cells.append(f"{sid}={r['value']} {cur.fetchone()['s']}")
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
            WHERE p.tenant_id = u.tenant_id AND NOT EXISTS (SELECT 1 FROM app.user_personas up
                  WHERE up.user_id = u.user_id AND up.persona_id = p.persona_id) LIMIT 1""",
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
            if DEMO.exists():
                spec = importlib.util.spec_from_file_location(f"usecase_{UC.name}_demo", DEMO)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                mod.demo(conn, ctx)
                print("Created demo conversations")
            else:
                print(f"No demo conversations in this use case ({DEMO} not found)")
        return 0 if verify(conn, ctx) else 1


if __name__ == "__main__":
    sys.exit(main())
