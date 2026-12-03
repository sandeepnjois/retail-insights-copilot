"""The retail pack's reference model host: model fits, the ric-model/v1 endpoints, and the boundary to the platform
(models are reached over HTTP only). No services needed. Run with the platform tests (`make test`)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from model_host.common import InputError
from model_host.data import load
from model_host.instock_scenario import InstockScenario
from model_host.labor_scenario import LaborScenario
from model_host.sales_forecast import SalesForecast, fit_holt
from model_host.server import app as model_host_app

from insights_copilot.predictive.contract import (
    ContractError,
    check_schema,
    from_descriptor,
)

PACK = Path(__file__).resolve().parents[1]
PLATFORM = PACK.parents[1] / "BE" / "src" / "insights_copilot"


@pytest.fixture(scope="module")
def ds():
    return load()


@pytest.fixture(scope="module")
def host():
    return TestClient(model_host_app)


# -- reference models -------------------------------------------------------------------------------------------
def test_holt_recovers_a_trend():
    import numpy as np
    y = 100 + 5 * np.arange(13, dtype=float)
    mean, sd = fit_holt(y).forecast(3)
    assert mean[0] == pytest.approx(165, rel=0.05)
    assert sd[0] <= sd[1] <= sd[2]                     # intervals widen with the horizon


def test_forecast_rows_and_interval(ds):
    m = SalesForecast(ds)
    p = m.predict({"store_ids": ["S101"], "horizon_weeks": 4, "history_weeks": 2})
    fc = [r for r in p.rows if r["type"] == "forecast"]
    assert [r["fiscal_week"] for r in fc] == [ds.last_week + i for i in range(1, 5)]
    assert all(r["lower"] < r["net_sales"] < r["upper"] for r in fc)
    assert len([r for r in p.rows if r["type"] == "actual"]) == 2
    assert {"mape_pct", "naive_mape_pct"} <= set(m.metrics)
    total = m.predict({"store_ids": ["S101", "S102"], "horizon_weeks": 2, "breakdown": "total", "history_weeks": 0})
    assert {r["series"] for r in total.rows} == {"Total"}
    with pytest.raises(InputError):
        m.predict({"store_ids": ["S999"]})


def test_labor_scenario_costs_and_honesty(ds):
    m = LaborScenario(ds)
    p = m.predict({"store_ids": ["S101"], "labor_change_pct": -10})
    by = {r["metric"]: r for r in p.rows}
    assert by["Labor hours per week"]["change_pct"] == pytest.approx(-10, abs=0.05)   # all days: hours -10%
    assert by["Labor cost per week"]["change"] < 0
    assert by["Net sales per week"]["scenario_low"] <= by["Net sales per week"]["scenario"] <= by["Net sales per week"]["scenario_high"]
    assert any("elasticity" in a for a in p.assumptions)
    weekdays = m.predict({"store_ids": ["S101"], "labor_change_pct": -10, "days": "weekdays"})
    assert -10 < {r["metric"]: r for r in weekdays.rows}["Labor hours per week"]["change_pct"] < 0
    assert m.predict({"labor_change_pct": -45}).warnings          # far outside the observed staffing range
    json.dumps(p.rows)                                            # plain JSON (no numpy scalars)


def test_instock_scenario_direction_and_category(ds):
    m = InstockScenario(ds)
    assert m.beta < 0                                             # more stock-outs, lower conversion
    better = {r["metric"]: r for r in m.predict({"store_ids": ["S101"], "target_oos_rate_pct": 1}).rows}
    assert better["Conversion rate"]["change"] > 0 and better["Net sales per week"]["change"] > 0
    cat = m.predict({"category": "Footwear", "oos_change_pts": -5, "breakdown": "by_store"})
    assert {r["scope"] for r in cat.rows} >= set(ds.stores)
    with pytest.raises(InputError):
        m.predict({"target_oos_rate_pct": 3, "oos_change_pts": -1})


def test_model_host_contract(host):
    cat = host.get("/models").json()
    assert cat["contract"] == "ric-model/v1" and len(cat["models"]) == 3
    for d in cat["models"]:
        check_schema(d["inputs"])
        assert host.get(f"/models/{d['key']}/health").json()["status"] == "ok"
    r = host.post("/models/labor-scenario/predict", json={"inputs": {"labor_change_pct": -10}})
    assert r.status_code == 200 and r.json()["rows"]
    bad = host.post("/models/labor-scenario/predict", json={"inputs": {"labor_change_pct": -90}})
    assert bad.status_code == 422 and "minimum" in bad.json()["detail"]
    assert host.post("/models/nope/predict", json={"inputs": {}}).status_code == 404


# -- registration and inputs --------------------------------------------------------------------------------------
def test_from_descriptor(host):
    f = from_descriptor(host.get("/models/sales-forecast").json())
    assert f["model_key"] == "sales-forecast" and f["kind"] == "forecast" and f["scope_input"] == "store_ids"
    assert f["model_version"] and f["examples"]
    with pytest.raises(ContractError):
        from_descriptor({"key": "x", "inputs": {"type": "array"}})
    with pytest.raises(ContractError):
        from_descriptor({"key": "x", "inputs": {"type": "object", "properties": {}}, "scope_input": "store_ids"})
    with pytest.raises(ContractError):
        from_descriptor({"key": "Bad Key!", "inputs": {"type": "object"}})


# -- package boundary ---------------------------------------------------------------------------------------------
def _imports(folder: Path) -> set[str]:
    names = set()
    for f in folder.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names.add(node.module.split(".")[0])
    return names


def test_model_host_is_independent_of_the_copilot():
    """Models are reached over HTTP only: neither package imports the other."""
    assert "insights_copilot" not in _imports(PACK / "model_host")
    assert "model_host" not in _imports(PLATFORM)
