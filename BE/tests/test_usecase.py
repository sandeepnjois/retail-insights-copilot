"""The use-case pack boundary: the platform reads every domain word, table and column from a pack. These tests load a
deliberately non-retail pack (tests/fixtures/clinics: clinics in regions, counted in months) and run the generic pieces
on it. No services needed."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

import duckdb
import pytest

from insights_copilot.diagnostics.engine import Diagnoser, Window, Words
from insights_copilot.diagnostics.tree import parse_tree
from insights_copilot.usecase import load, scope_item

PACK = load(Path(__file__).parent / "fixtures" / "clinics")


def test_binding_words_and_period():
    s, p = PACK.scope, PACK.period
    assert (s.table, s.id, s.unit, s.units, s.group) == ("dim_clinic", "clinic_id", "clinic", "clinics", "region")
    assert p.start_of(1) == date(2025, 1, 1) and p.end_of(1) == date(2025, 1, 30) and p.start_of(2) == date(2025, 1, 31)
    assert (p.start_date, p.end_date) == (date(2025, 1, 1), date(2025, 6, 29))
    ctx = PACK.context
    assert ctx["scope_unit"] == "clinics" and ctx["period_names"] == "months" and ctx["assistant_name"] == "Care Insights"
    assert PACK.app_columns.scope == "clinic_id" and PACK.app_columns.knowledge_refs == "protocol_refs"


def test_scope_query_and_items():
    sql = PACK.scope.query("tenant")
    assert sql.startswith("SELECT clinic_id::text AS id, clinic_name::text AS name, region_id::text AS group_id")
    assert "FROM tenant.dim_clinic WHERE clinic_id::text = ANY(%s)" in sql
    item = scope_item({"id": "C1", "name": "Northside", "group_id": "R1", "group_name": "North", "town": "Ely"})
    assert item == {"id": "C1", "name": "Northside", "group_id": "R1", "group_name": "North", "attrs": {"town": "Ely"}}
    two = [item, {**item, "id": "C2"}]
    assert PACK.scope_label([item]) == "Northside (C1)"
    assert PACK.scope_label(two) == "2 clinics in the North region"


def test_descriptions_and_ui_use_the_packs_words():
    text = PACK.describe("KPIs by {period} for the caller's {units}, e.g. {example:kpi_code}; {example:unknown}.")
    assert text == 'KPIs by month for the caller\'s clinics, e.g. "CL_01" (Visits vs target); ....'
    ui = PACK.ui
    assert ui["app_name"] == "Care Insights" and ui["organization"] == "Riverside Care"
    assert ui["words"]["units"] == "clinics" and ui["words"]["knowledge_short"] == "protocol"
    assert ui["reference_regex"] == "PROT-\\d{2}" and "nps" in PACK.acronyms
    assert PACK.speech == [{"pattern": "PROT-(\\d+)", "say": "protocol \\1"}]


def test_binding_identifiers_are_checked():
    from insights_copilot.usecase import UseCase
    bad = UseCase(raw={"binding": {"scope": {"table": "dim; DROP", "id": "a", "name": "b"}}}, path=Path("x"))
    with pytest.raises(ValueError, match="plain SQL identifier"):
        _ = bad.scope


# -- the driver-tree engine on non-retail data -------------------------------------------------------------------------
TREE = {
    "key": "visits", "name": "Visits", "description": "Why visits moved", "kpis": ["CL_01"], "personas": ["lead"],
    "questions": ["Why did visits drop?"], "baseline": "previous",
    "sources": {"monthly": {"from": "fact_visits", "period": "month_no", "scope": "clinic_id",
                            "dimensions": {"clinic": "clinic_id", "service": "service"}}},
    "root": {"id": "visits", "label": "Visits", "unit": "count", "source": "monthly",
             "value": {"sum": "SUM(visits)"}, "decomposition": "multiplicative", "segments": ["service"],
             "children": [
                 {"id": "slots", "label": "Booked slots", "unit": "count", "source": "monthly",
                  "value": {"sum": "SUM(slots)"}},
                 {"id": "attendance", "label": "Attendance rate", "unit": "percent", "source": "monthly",
                  "value": {"num": "SUM(visits)", "den": "SUM(slots)", "scale": 100}}]},
}


@pytest.fixture(scope="module")
def run():
    con = duckdb.connect()
    rows = []
    for m in range(1, 7):
        for c in ("C1", "C2"):
            for svc in ("Physio", "Dental"):
                slots = 100
                visits = 60 if (c == "C1" and svc == "Physio" and m >= 5) else 90     # C1 physio no-shows in months 5-6
                rows.append((c, m, svc, slots, visits))
    con.execute("CREATE TABLE fact_visits (clinic_id TEXT, month_no INT, service TEXT, slots INT, visits INT)")
    con.executemany("INSERT INTO fact_visits VALUES (?, ?, ?, ?, ?)", rows)

    async def _run(sql: str) -> list[dict]:
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    return _run


WORDS = Words(period=PACK.period.name, periods=PACK.period.names, unit=PACK.scope.unit, units=PACK.scope.units,
              column=PACK.period.column)


def test_engine_walks_a_non_retail_tree_in_the_packs_words(run):
    async def go():
        d = Diagnoser(parse_tree(TREE), run, ["C1", "C2"], WORDS)
        w = await d.window(5, 6, "previous", scope_ids=["C1"])
        return w, await d.diagnose(w)
    w, r = asyncio.run(go())
    assert w.focus_label() == "months 5-6" and w.base_label() == "months 3-4"
    nodes = {n["id"]: n for n in r["nodes"]}
    assert nodes["attendance"]["status"] == "root_cause" and nodes["slots"]["status"] in ("stable", "minor")
    assert abs(nodes["slots"]["contribution"] + nodes["attendance"]["contribution"] - nodes["visits"]["delta"]) < 1e-6
    assert nodes["visits"]["hotspot"]["segment"] == "Physio"
    assert r["period"]["focus"]["scope"] == ["C1"] and r["period"]["focus"]["periods"] == [5, 6]


def test_engine_peer_window_and_trend_rows(run):
    async def go():
        d = Diagnoser(parse_tree(TREE), run, ["C1", "C2"], WORDS)
        peers = await d.window(5, 6, "peers", scope_ids=["C1"])
        trend = await d.trend(Window(list(range(1, 7)), [], ["C1"], ["C1"], "periods", words=WORDS), "visits")
        return peers, trend
    peers, trend = asyncio.run(go())
    assert peers.base_label() == "other clinics (C2), same months"
    assert trend["columns"][:2] == ["month_no", "side"] and trend["rows"][0]["month_no"] == 1
