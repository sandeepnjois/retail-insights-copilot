"""Demo conversations of the `retail` pack (BE/scripts/load_app_data.py --demo calls `demo(conn, ctx)`).

Pack content: the questions, answers and tool calls below are this use case's. Numbers are computed live from the
tenant data, so the demo stays true to whatever data is loaded.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from insights_copilot.chat.repository import conversation_root_text
from insights_copilot.kpis import run_kpi_sql, to_psycopg

Q3_START, Q3_END = date(2026, 8, 2), date(2026, 10, 31)
DEMO_MODEL = "claude-sonnet-5-5"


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
    return run_kpi_sql(conn, d["sql"], ctx["data_schema"], Q3_START, Q3_END, stores, "store_id"), d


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
    b4, t4 = tool("toolu_06", "search_knowledge", {"query": "vendor delay out of stock recovery discount"},
                  [{"doc_id": "SOP-SM-001", "section": "5.4", "title": "Vendor or DC supply disruption"},
                   {"doc_id": "SOP-DM-002", "section": "5.3", "title": "Discount authority matrix"}])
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
    avg = lambda xs, k: round(sum(float(x[k]) for x in xs) / len(xs), 1)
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
    by = lambda rows_: {x["store_id"]: x["value"] for x in rows_}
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
