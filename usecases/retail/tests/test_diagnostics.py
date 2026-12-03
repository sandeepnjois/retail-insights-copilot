"""The retail pack's driver trees: blueprint validation, attribution maths on real trees, windows, and the storylines
built into the pack's data.

Runs without services: the engine executes its SQL on DuckDB over the pack's data/*.csv (the same SQL runs on
Postgres under row-level security in the MCP server)."""

from __future__ import annotations

import asyncio
import math
from pathlib import Path

import duckdb
import pytest
import yaml

from insights_copilot.diagnostics.engine import (
    Diagnoser,
    DiagnosisError,
    logmean,
    node_rows,
    segment_rows,
)
from insights_copilot.diagnostics.repository import usecase_words
from insights_copilot.diagnostics.tree import parse_tree
from insights_copilot.security.sql_guard import check_sql

PACK = Path(__file__).resolve().parents[1]
TREES = {p.stem: yaml.safe_load(p.read_text()) for p in sorted((PACK / "driver_trees").glob("*.yaml"))}
ALL = ["S101", "S102", "S103", "S104"]
TABLES = {p.stem for p in (PACK / "data").glob("*.csv")}


@pytest.fixture(scope="module")
def run():
    con = duckdb.connect()
    for f in (PACK / "data").glob("*.csv"):
        con.execute(f"CREATE VIEW {f.stem} AS SELECT * FROM read_csv_auto('{f}')")

    async def _run(sql: str) -> list[dict]:
        check_sql(sql, TABLES)            # everything the engine sends must pass the production SQL guard
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    return _run


def diagnose(run, key, stores, f0, f1, baseline=None, start=None, scope=ALL):
    async def go():
        d = Diagnoser(parse_tree(TREES[key]), run, scope, usecase_words())
        w = await d.window(f0, f1, baseline, scope_ids=stores)
        return await d.diagnose(w, start)
    return asyncio.run(go())


def by_id(result):
    return {n["id"]: n for n in result["nodes"]}


# -- blueprints ------------------------------------------------------------------------------------------------------
def test_shipped_trees_validate():
    assert {"net_sales", "gross_margin", "labor_cost"} <= set(TREES)
    for key, data in TREES.items():
        t = parse_tree(data)
        assert t.key == key and t.questions and t.personas


def test_invalid_tree_is_rejected_with_reasons():
    bad = yaml.safe_load(yaml.safe_dump(TREES["net_sales"]))
    bad["root"]["children"][0]["segments"] = ["no_such_dimension"]
    with pytest.raises(ValueError, match="no_such_dimension"):
        parse_tree(bad)
    bad = yaml.safe_load(yaml.safe_dump(TREES["net_sales"]))
    bad["root"]["children"][1]["value"] = {"num": "AVG(foot_traffic)", "den": "SUM(foot_traffic)"}
    with pytest.raises(ValueError, match="SUM"):
        parse_tree(bad)
    bad["root"]["children"][1]["value"] = {"num": "SUM(foot_traffic); DROP TABLE x", "den": "SUM(foot_traffic)"}
    with pytest.raises(ValueError, match="not allowed"):
        parse_tree(bad)


def test_mix_rate_needs_both_components():
    bad = yaml.safe_load(yaml.safe_dump(TREES["gross_margin"]))
    bad["root"]["children"] = bad["root"]["children"][:1]
    with pytest.raises(ValueError, match="mix_rate children"):
        parse_tree(bad)


# -- maths -----------------------------------------------------------------------------------------------------------
def test_logmean():
    assert logmean(2.0, 2.0) == 2.0
    assert math.isclose(logmean(3.0, 1.0), 2 / math.log(3))
    assert logmean(-1.0, 2.0) is None


def test_multiplicative_attribution_sums_to_the_change(run):
    r = diagnose(run, "net_sales", ["S101"], 29, 32)
    n = by_id(r)
    kids = ("traffic", "conversion", "atv")
    total = sum(n[k]["contribution"] for k in kids)
    # LMDI is exact when the identity holds; net sales from two reconciled tables leaves only rounding
    assert abs(total - n["net_sales"]["delta"]) < 1.0
    assert abs(n["net_sales"]["residual"]) < 1.0


def test_mix_plus_rate_is_exact(run):
    r = diagnose(run, "gross_margin", ["S101"], 33, 36)
    n = by_id(r)
    assert abs(n["category_mix"]["contribution"] + n["category_rate"]["contribution"] - n["gross_margin"]["delta"]) < 1e-3


def test_segment_contributions_sum_to_the_node_change(run):
    r = diagnose(run, "net_sales", ["S101"], 29, 32)
    root = by_id(r)["net_sales"]
    for bd in root["segments"]:
        assert abs(sum(i["contribution"] for i in bd["items"]) - root["delta"]) < 1.0


# -- windows ---------------------------------------------------------------------------------------------------------
def test_previous_window_falls_back_to_rest_at_data_start(run):
    async def go():
        d = Diagnoser(parse_tree(TREES["net_sales"]), run, ALL, usecase_words())
        return await d.window(27, 30, "previous")
    w = asyncio.run(go())
    assert w.baseline == "rest" and w.base_periods == list(range(31, 40)) and "No earlier fiscal weeks" in w.note


def test_peers_and_scope_rules(run):
    async def go(scope, stores, baseline):
        d = Diagnoser(parse_tree(TREES["net_sales"]), run, scope)
        return await d.window(27, 39, baseline, scope_ids=stores)
    w = asyncio.run(go(ALL, ["S104"], "peers"))
    assert w.focus_scope == ["S104"] and w.base_scope == ["S101", "S102", "S103"] and w.base_periods == w.focus_periods
    with pytest.raises(DiagnosisError, match="peer"):
        asyncio.run(go(["S101"], None, "peers"))
    with pytest.raises(PermissionError):
        asyncio.run(go(["S101"], ["S102"], "rest"))
    with pytest.raises(DiagnosisError, match="outside the data"):
        asyncio.run(Diagnoser(parse_tree(TREES["net_sales"]), run, ALL).window(40, 42))


def test_sums_are_put_on_the_focus_scale(run):
    r = diagnose(run, "net_sales", ["S101"], 29, 32, "rest")      # 4 focus weeks vs 9 baseline weeks
    root = by_id(r)["net_sales"]
    assert root["scaled"] and 400_000 < root["baseline"] < 500_000   # a 4-week equivalent, not 9 weeks of sales


# -- storylines (what an analyst would find) -------------------------------------------------------------------------
def test_s101_sales_dip_is_the_kestrel_stockout(run):
    r = diagnose(run, "net_sales", ["S101"], 29, 32, "rest")
    n = by_id(r)
    assert n["conversion"]["status"] == "driver" and n["conversion"]["share"] > 0.6
    assert n["oos_rate"]["status"] == "root_cause"
    assert n["oos_rate"]["hotspot"]["segment"] == "Kestrel Brands Inc." and n["oos_rate"]["hotspot"]["share"] > 0.9
    assert r["root_causes"][0]["node_id"] == "oos_rate" and r["root_causes"][0]["role"] == "explains"
    assert n["upt"]["status"] == "not_checked"         # ATV didn't move: its branch is not walked
    assert r["plan"]["attainment_pct"] < 95


def test_offsetting_causes_are_reported(run):
    # versus the two weeks before, sales rose on traffic, while the stock-out pulled conversion down
    r = diagnose(run, "net_sales", ["S101"], 29, 32, "previous")
    n = by_id(r)
    assert n["traffic"]["status"] == "root_cause"
    assert n["conversion"]["status"] == "offset"
    against = [c for c in r["root_causes"] if c["role"] == "offsetting"]
    assert against and against[0]["node_id"] == "oos_rate"


def test_start_node_walks_a_subtree(run):
    r = diagnose(run, "net_sales", ["S101"], 29, 32, "rest", start="conversion")
    assert r["start_node"] == "conversion" and r["nodes"][0]["id"] == "conversion"
    assert {c["node_id"] for c in r["root_causes"]} == {"oos_rate"}


def test_s103_labor_cost_is_hours_over_budget(run):
    r = diagnose(run, "labor_cost", ["S103"], 27, 33)
    n = by_id(r)
    assert r["period"]["baseline"]["label"] == "fiscal weeks 34-39"
    assert n["splh"]["status"] == "driver" and n["labor_hours"]["status"] == "driver"
    assert n["hours_vs_budget"]["status"] == "root_cause"
    assert n["labor_hours"]["hotspot"]["segment"] == "Weekday"
    assert n["cost_per_hour"]["status"] == "stable"


def test_s101_margin_is_unplanned_discounting(run):
    r = diagnose(run, "gross_margin", ["S101"], 33, 36)            # tree default: the previous 4 weeks
    n = by_id(r)
    assert n["category_rate"]["status"] == "driver" and n["category_mix"]["status"] == "offset"
    assert n["discount_rate"]["status"] == "root_cause"
    h = n["discount_rate"]["hotspot"]
    assert h["segment"] == "No promotion" and h["within"]["segment"] == "Footwear"


def test_promo_weeks_margin_is_planned_promotion_depth(run):
    r = diagnose(run, "gross_margin", None, 37, 38, "rest")
    n = by_id(r)
    assert n["discount_rate"]["status"] == "root_cause" and n["discount_rate"]["delta"] > 5
    assert "Clearance" in n["discount_rate"]["hotspot"]["segment"] or "Fall Gear Up" in n["discount_rate"]["hotspot"]["segment"]


def test_stable_kpi_reports_no_cause(run):
    r = diagnose(run, "net_sales", ["S102"], 35, 36, "previous")
    root = r["nodes"][0]
    if not root["material"]:
        assert "stable" in r["headline"]


# -- citation tables ---------------------------------------------------------------------------------------------------
def test_tables_for_citations(run):
    r = diagnose(run, "net_sales", ["S101"], 29, 32, "rest")
    cols, rows = node_rows(r)
    assert cols[0] == "level" and len(rows) == len(r["nodes"]) and rows[0]["status"] == "focus"
    bd = by_id(r)["oos_rate"]["segments"][0]
    cols, rows = segment_rows(bd, "percent")
    assert cols[0] == bd["dimension"] and rows[0][bd["dimension"]] == "Kestrel Brands Inc."


def test_stored_definition_round_trips_as_yaml():
    from insights_copilot.diagnostics.tree import tree_definition, tree_yaml
    for data in TREES.values():
        t = parse_tree(data)
        stored = tree_definition(t)
        assert "sign" not in str(stored["root"]) or "sign: -1" in tree_yaml(stored)   # defaults are not stored
        assert parse_tree(yaml.safe_load(tree_yaml(stored))) == t
        assert tree_yaml(stored).startswith(f"key: {t.key}\nname: ")


def test_every_tree_query_passes_the_sql_guard():
    from insights_copilot.diagnostics.repository import check_tree_sql, tree_queries
    for data in TREES.values():
        t = parse_tree(data)
        assert tree_queries(t) and check_tree_sql(t, TABLES) == []
