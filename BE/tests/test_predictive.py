"""Predictive models: the reference model host (fits, contract endpoints), the copilot's contract client (protocol
adapters over a mocked HTTP transport), input / data-scope checks, model citations, and the boundary between the
two packages. No services needed."""

from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from model_host.common import InputError
from model_host.data import load
from model_host.instock_scenario import InstockScenario
from model_host.labor_scenario import LaborScenario
from model_host.sales_forecast import SalesForecast, fit_holt
from model_host.server import app as model_host_app
from retail_insights_copilot.agents.citations import CitationCollector, citation_key, describe
from retail_insights_copilot.copilot.orchestrator import model_list, renumber_citations, split_cite_groups
from retail_insights_copilot.predictive.clients import (MlflowInvocations, ModelError, RicModelV1, auth_headers,
                                                        client_for)
from retail_insights_copilot.predictive.contract import (ContractError, ScopeError, check_schema, from_descriptor,
                                                         prepare_inputs, schema_brief)

BE = Path(__file__).resolve().parents[1]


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


MODEL = {"scope_input": "store_ids", "input_schema": {
    "type": "object", "additionalProperties": False, "required": ["change"],
    "properties": {"store_ids": {"type": "array", "items": {"type": "string"}},
                   "change": {"type": "number", "minimum": -50, "maximum": 50}}}}


def test_prepare_inputs_scope_and_schema():
    assert prepare_inputs(MODEL, {"change": -10}, ["S101", "S102"])["store_ids"] == ["S101", "S102"]   # filled
    assert prepare_inputs(MODEL, {"change": 1, "store_ids": "S102"}, ["S101", "S102"])["store_ids"] == ["S102"]
    with pytest.raises(ScopeError):
        prepare_inputs(MODEL, {"change": 1, "store_ids": ["S101", "S104"]}, ["S101"])
    with pytest.raises(ScopeError):
        prepare_inputs(MODEL, {"change": 1}, [])
    with pytest.raises(ContractError, match="minimum"):
        prepare_inputs(MODEL, {"change": -90}, ["S101"])
    with pytest.raises(ContractError):
        prepare_inputs(MODEL, {"change": 1, "surprise": True}, ["S101"])
    with pytest.raises(ContractError):
        prepare_inputs(MODEL, {"store_ids": ["S101"]}, ["S101"])          # required input missing
    assert any(line.startswith("change (number") and "required" in line for line in schema_brief(MODEL["input_schema"]))


# -- protocol adapters (mocked HTTP) ----------------------------------------------------------------------------
def _transport(handler):
    return httpx.MockTransport(handler)


def test_ric_v1_predict_normalises():
    asyncio.run(_test_ric_v1_predict_normalises())


async def _test_ric_v1_predict_normalises():
    def handler(req: httpx.Request):
        assert req.url.path == "/m/predict" and json.loads(req.content)["inputs"] == {"x": 1}
        body = {"version": "2", "title": "T", "columns": ["a", "b"], "rows": [{"a": 1, "b": float("nan"), "c": "dropped"}],
                "summary": {"k": {"nested": 1}}, "assumptions": ["A"], "warnings": ["W"]}
        return httpx.Response(200, content=json.dumps(body).encode(),     # NaN, as Python's json.dumps writes it
                              headers={"content-type": "application/json"})
    res = await RicModelV1("http://h/m", {}, 5000, _transport(handler)).predict({"x": 1})
    assert res.columns == ["a", "b"] and res.rows == [{"a": 1, "b": None}]
    assert res.summary == {"k": "{'nested': 1}"} and res.warnings == ["W"] and res.version == "2"


def test_ric_v1_errors():
    asyncio.run(_test_ric_v1_errors())


async def _test_ric_v1_errors():
    def handler(req):
        return httpx.Response(422, json={"detail": "bad input"}) if req.method == "POST" else httpx.Response(200, json={"x": 1})
    c = RicModelV1("http://h/m", {}, 5000, _transport(handler))
    with pytest.raises(ModelError) as e:
        await c.predict({})
    assert e.value.status == 422 and "bad input" in str(e.value)
    with pytest.raises(ModelError, match="descriptor"):
        await c.describe()                                         # no "contract": "ric-model/v1"
    down = RicModelV1("http://h/m", {}, 5000, _transport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("x"))))
    assert (await down.health()).status == "error"


def test_mlflow_invocations_shapes():
    asyncio.run(_test_mlflow_invocations_shapes())


async def _test_mlflow_invocations_shapes():
    replies = iter([{"predictions": [1.5, 2.5]}, {"predictions": {"y": [1, 2], "lo": [0, 1]}}, [{"y": 3}]])
    c = MlflowInvocations("http://h/serve", {}, 5000, _transport(lambda r: httpx.Response(200, json=next(replies))))
    assert (await c.predict({})).rows == [{"prediction": 1.5}, {"prediction": 2.5}]
    assert (await c.predict({})).rows == [{"y": 1, "lo": 0}, {"y": 2, "lo": 1}]
    assert (await c.predict({})).rows == [{"y": 3}]


def test_auth_headers(monkeypatch):
    assert auth_headers(None) == {}
    with pytest.raises(ModelError):
        auth_headers("LLM_GATEWAY_API_KEY")                       # only MODEL_* variables may be sent to a model
    with pytest.raises(ModelError):
        auth_headers("MODEL_UNSET_TOKEN_FOR_TEST")
    monkeypatch.setenv("MODEL_TEST_TOKEN", "t0k")
    assert auth_headers("MODEL_TEST_TOKEN") == {"Authorization": "Bearer t0k"}
    with pytest.raises(ModelError):
        client_for({"protocol": "grpc", "endpoint_url": "http://h"})


# -- citations and the orchestrator -------------------------------------------------------------------------------
def test_model_citations():
    c = {"kind": "model", "title": "Labor -10%", "model_key": "labor", "model_name": "Labor what-if",
         "model_version": "1.0.0", "inputs": {"labor_change_pct": -10}}
    col = CitationCollector("M", 1)
    sid = col.add(c, "scenario_analyst", {"columns": ["metric", "change"], "rows": [{"metric": "x", "change": 1}]})
    assert sid == "M1" and col.add(dict(c), "scenario_analyst") == "M1"                 # same run, same id
    assert citation_key({**c, "inputs": {"labor_change_pct": -20}}) != citation_key(c)
    assert "MODEL ESTIMATE" in describe(col.items[0])
    cites = [{"id": "M101"}, {"id": "D1"}]
    out = renumber_citations("up [M101] and [D1]", cites, [], [])
    assert out == "up [M1] and [D1]" and cites[0]["id"] == "M1"
    assert split_cite_groups("[D1, M2]") == "[D1][M2]"
    assert "Labor what-if (simulation): Does X." in model_list([{"name": "Labor what-if", "kind": "simulation",
                                                                   "description": "Does X. More detail."}])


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
    assert "retail_insights_copilot" not in _imports(BE / "model_host")
    assert "model_host" not in _imports(BE / "src" / "retail_insights_copilot")
