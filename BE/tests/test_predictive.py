"""Predictive models, platform side: the contract client (protocol adapters over a mocked HTTP transport), input /
data-scope checks and model citations. No services needed. (A pack's reference model host is tested in the pack.)"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from insights_copilot.agents.citations import CitationCollector, citation_key, describe
from insights_copilot.copilot.orchestrator import (
    model_list,
    renumber_citations,
    split_cite_groups,
)
from insights_copilot.predictive.clients import (
    MlflowInvocations,
    ModelError,
    RicModelV1,
    auth_headers,
    client_for,
)
from insights_copilot.predictive.contract import (
    ContractError,
    ScopeError,
    prepare_inputs,
    schema_brief,
)

MODEL = {"scope_input": "unit_ids", "input_schema": {
    "type": "object", "additionalProperties": False, "required": ["change"],
    "properties": {"unit_ids": {"type": "array", "items": {"type": "string"}},
                   "change": {"type": "number", "minimum": -50, "maximum": 50}}}}


def test_prepare_inputs_scope_and_schema():
    assert prepare_inputs(MODEL, {"change": -10}, ["U1", "U2"])["unit_ids"] == ["U1", "U2"]   # filled
    assert prepare_inputs(MODEL, {"change": 1, "unit_ids": "U2"}, ["U1", "U2"])["unit_ids"] == ["U2"]
    with pytest.raises(ScopeError):
        prepare_inputs(MODEL, {"change": 1, "unit_ids": ["U1", "U4"]}, ["U1"])
    with pytest.raises(ScopeError):
        prepare_inputs(MODEL, {"change": 1}, [])
    with pytest.raises(ContractError, match="minimum"):
        prepare_inputs(MODEL, {"change": -90}, ["U1"])
    with pytest.raises(ContractError):
        prepare_inputs(MODEL, {"change": 1, "surprise": True}, ["U1"])
    with pytest.raises(ContractError):
        prepare_inputs(MODEL, {"unit_ids": ["U1"]}, ["U1"])          # required input missing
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


