"""The copilot's direct KPI lookup (`lookup_kpis`): the user's governed KPI definitions as the orchestrator reads
them, without a specialist agent. Names, meanings, formulas and every target band; never the internal KPI codes.
No services needed."""

from __future__ import annotations

from retail_insights_copilot.agents.citations import citation_key, describe
from retail_insights_copilot.copilot.orchestrator import describe_prior, kpi_catalog_source, target_bands

KPIS = [
    {"kpi_code": "K_01", "kpi_name": "Completion Rate", "kpi_role": "primary", "description": "Share of jobs completed.",
     "formula": "SUM(done) / SUM(jobs) * 100", "unit": "percent", "direction": "higher_is_better",
     "targets": [{"store_id": None, "green": 95.0, "red": 90.0}]},
    {"kpi_code": "K_02", "kpi_name": "Backlog Ratio (BR)", "kpi_role": "driver", "description": "Open work vs capacity.",
     "formula": "SUM(open) / SUM(capacity)", "unit": "ratio", "direction": "lower_is_better",
     "targets": [{"store_id": "A1", "green": 1.0, "red": 1.5}, {"store_id": "A2", "green": 1.2, "red": 1.8}]},
]


def test_target_bands_read_as_words():
    assert target_bands(KPIS[0]) == "green at or above 95%, red below 90%, amber in between"
    assert target_bands(KPIS[1]) == ("A1: green at or below 1, red above 1.5, amber in between; "
                                     "A2: green at or below 1.2, red above 1.8, amber in between")
    assert target_bands({"direction": "higher_is_better", "targets": []}) == "no target set"


def test_catalog_text_has_no_codes_and_quotes_the_formula():
    chosen, text = kpi_catalog_source(KPIS, [])
    assert [k["kpi_code"] for k in chosen] == ["K_01", "K_02"]          # all of the user's KPIs
    assert "K_01" not in text and "K_02" not in text                    # codes are internal ids
    assert "`SUM(done) / SUM(jobs) * 100`" in text                      # the formula verbatim, as code
    assert "Completion Rate (measured on)" in text and "Backlog Ratio (BR) (driver KPI)" in text
    assert "higher is better" in text and "lower is better" in text


def test_catalog_lookup_by_name_or_acronym():
    chosen, _ = kpi_catalog_source(KPIS, ["how is the completion rate worked out"])
    assert [k["kpi_code"] for k in chosen] == ["K_01"]
    chosen, _ = kpi_catalog_source(KPIS, ["BR"])
    assert [k["kpi_code"] for k in chosen] == ["K_02"]
    chosen, _ = kpi_catalog_source(KPIS, ["something else"])            # names none: the whole catalog
    assert len(chosen) == 2


def test_catalog_source_described_and_reusable():
    src = {"id": "D1", "kind": "kpi_catalog", "key": "K_01", "title": "Completion Rate: definition and targets",
           "kpis": [{"name": "Completion Rate", "description": "Share of jobs completed.",
                     "formula": "SUM(done) / SUM(jobs) * 100", "targets": target_bands(KPIS[0])}]}
    assert citation_key(src) == "kpi_catalog:K_01"
    assert "governed KPI catalog" in describe(src) and "Completion Rate" in describe(src)
    prior = describe_prior([src])                       # a follow-up sees the definitions, not just a title
    assert "`SUM(done) / SUM(jobs) * 100`" in prior and "green at or above 95%" in prior
