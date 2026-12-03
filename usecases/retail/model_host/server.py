"""HTTP server for the reference models, implementing the `ric-model/v1` contract (docs/model-contract.md).

    GET  /models                      catalog: every model's descriptor + its endpoint URL (for discovery)
    GET  /models/{key}                descriptor: name, kind, version, input JSON Schema, outputs, training, limits
    GET  /models/{key}/health         {"status": "ok", "version": ...}
    POST /models/{key}/predict        {"inputs": {...}, "request_id": "..."} -> table + summary + assumptions

Each model's endpoint URL is `http://<host>:<port>/models/<key>`; that is what an admin registers in the copilot.
Auth: when MODEL_HOST_TOKEN is set, every route except /health needs `Authorization: Bearer <token>`.

Run:  uv run python -m model_host.server      (MODEL_HOST_PORT, default 8201)
"""

from __future__ import annotations

import hmac
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import jsonschema
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from model_host.common import InputError
from model_host.data import load
from model_host.instock_scenario import InstockScenario
from model_host.labor_scenario import LaborScenario
from model_host.sales_forecast import SalesForecast

load_dotenv(Path(__file__).resolve().parents[3] / ".env")       # the repo root (usecases/<name>/model_host/..)
CONTRACT = "ric-model/v1"
log = logging.getLogger("model_host")

app = FastAPI(title="Reference model host", version="1.0.0",
              description="Predictive models served over the ric-model/v1 contract.")
_models: dict = {}
_fitted_at = ""


def models() -> dict:
    global _fitted_at
    if not _models:
        t0 = time.perf_counter()
        ds = load()
        for m in (SalesForecast(ds), LaborScenario(ds), InstockScenario(ds)):
            _models[m.descriptor()["key"]] = m
        _fitted_at = datetime.now(UTC).isoformat(timespec="seconds")
        log.info("fitted %d models in %.1fs", len(_models), time.perf_counter() - t0)
    return _models


def descriptor(key: str, request: Request) -> dict:
    d = models()[key].descriptor()
    d["training"]["fitted_at"] = _fitted_at
    return {"contract": CONTRACT, **d, "endpoint": str(request.url_for("model", key=key))}


@app.middleware("http")
async def auth(request: Request, call_next):
    token = os.getenv("MODEL_HOST_TOKEN", "")
    if token and not request.url.path.endswith("/health") and request.url.path not in ("/docs", "/openapi.json"):
        sent = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(sent.encode(), token.encode()):
            return JSONResponse({"detail": "Missing or invalid bearer token."}, status_code=401)
    return await call_next(request)


def _model(key: str):
    if key not in models():
        raise HTTPException(404, f"No model '{key}'. Models: {', '.join(models())}.")
    return models()[key]


class PredictRequest(BaseModel):
    inputs: dict = Field(default_factory=dict)
    request_id: str | None = None


@app.get("/models")
async def catalog(request: Request) -> dict:
    return {"contract": CONTRACT, "models": [descriptor(k, request) for k in models()]}


@app.get("/models/{key}", name="model")
async def model(key: str, request: Request) -> dict:
    _model(key)
    return descriptor(key, request)


@app.get("/models/{key}/health")
async def health(key: str) -> dict:
    m = _model(key)
    return {"status": "ok", "version": m.descriptor()["version"], "fitted_at": _fitted_at}


@app.post("/models/{key}/predict")
async def predict(key: str, body: PredictRequest) -> dict:
    m = _model(key)
    d = m.descriptor()
    try:
        jsonschema.validate(body.inputs, d["inputs"])
        p = m.predict(body.inputs)
    except jsonschema.ValidationError as e:
        raise HTTPException(422, f"Invalid input{' ' + '.'.join(map(str, e.path)) if e.path else ''}: {e.message}") from e
    except InputError as e:
        raise HTTPException(422, str(e)) from e
    return {"contract": CONTRACT, "model": key, "version": d["version"], "request_id": body.request_id,
            "title": p.title, "columns": p.columns, "rows": p.rows, "summary": p.summary, "interval": p.interval,
            "assumptions": p.assumptions, "warnings": p.warnings,
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="[model-host] %(levelname)s %(message)s")
    models()                                   # fit before accepting traffic
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("MODEL_HOST_PORT", "8201")), log_level="warning")


if __name__ == "__main__":
    main()
