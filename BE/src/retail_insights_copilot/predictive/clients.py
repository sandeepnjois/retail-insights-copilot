"""Protocol adapters: how the copilot talks to a model endpoint. One class per API contract.

    ric-model/v1        GET {url} descriptor · GET {url}/health · POST {url}/predict      (docs/model-contract.md)
    mlflow-invocations  GET {url}/ping · POST {url}/invocations {"inputs": ...}           (MLflow / Databricks serving)

Every adapter returns the same normalised `ModelResult` (a table + summary + assumptions + warnings), so the rest
of the copilot (citations, charts, data cards, exports) treats every model alike. To support another serving
platform (SageMaker, Azure ML, KServe, a partner API), add an adapter here and its name to PROTOCOLS and to the
`protocol` check in db/app/013_model_registry.sql.

Auth: the registry stores the *name* of an environment variable (MODEL_*) whose value is sent as a bearer token.
Only the user's data scope and the model inputs leave the copilot: no user identity, no conversation text.
"""

from __future__ import annotations

import math
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

MAX_ROWS = 2000
CONTRACT = "ric-model/v1"
SECRET_REF = re.compile(r"^MODEL_[A-Z0-9_]+$")


class ModelError(Exception):
    """The endpoint failed or answered outside its contract. `status` is the HTTP status when there was one."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class ModelResult:
    version: str
    title: str
    columns: list[str]
    rows: list[dict]
    summary: dict = field(default_factory=dict)
    assumptions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    interval: float | None = None
    truncated: bool = False
    duration_ms: int = 0


@dataclass
class Health:
    status: str                  # ok | error
    latency_ms: int
    version: str | None = None
    error: str | None = None


def _scalar(v: Any) -> Any:
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def normalise_table(columns: Any, rows: Any) -> tuple[list[str], list[dict], bool]:
    """Rows as a list of flat dicts with JSON scalars, columns in a stable order, capped at MAX_ROWS."""
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ModelError("The model's rows must be a list of objects.")
    cols = [str(c) for c in columns] if isinstance(columns, list) and columns else \
        list(dict.fromkeys(k for r in rows for k in r))
    out = [{c: _scalar(r.get(c)) for c in cols} for r in rows[:MAX_ROWS]]
    return cols, out, len(rows) > MAX_ROWS


def auth_headers(secret_ref: str | None) -> dict[str, str]:
    if not secret_ref:
        return {}
    if not SECRET_REF.match(secret_ref):
        raise ModelError("The model's secret reference must be an environment variable named MODEL_*.")
    token = os.getenv(secret_ref, "")
    if not token:
        raise ModelError(f"The environment variable {secret_ref} (the model's token) is not set on this server.")
    return {"Authorization": f"Bearer {token}"}


class _Http:
    def __init__(self, url: str, headers: dict, timeout_ms: int, transport: httpx.AsyncBaseTransport | None):
        self.url = url.rstrip("/")
        self.headers, self.timeout, self.transport = headers, timeout_ms / 1000, transport

    async def call(self, method: str, path: str, json: dict | None = None) -> Any:
        async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=min(5, self.timeout)),
                                     headers=self.headers, transport=self.transport, follow_redirects=False) as h:
            try:
                r = await h.request(method, f"{self.url}{path}", json=json)
            except httpx.TimeoutException as e:
                raise ModelError(f"The model endpoint did not answer within {self.timeout:g}s.") from e
            except httpx.HTTPError as e:
                raise ModelError(f"Could not reach the model endpoint ({type(e).__name__}).") from e
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail") or r.json().get("message") or r.text
            except ValueError:
                detail = r.text
            raise ModelError(f"{str(detail)[:500]}", r.status_code)
        try:
            return r.json()
        except ValueError as e:
            raise ModelError("The model endpoint did not return JSON.") from e

    async def timed_health(self, path: str) -> Health:
        t0 = time.perf_counter()
        try:
            body = await self.call("GET", path)
        except ModelError as e:
            return Health("error", int((time.perf_counter() - t0) * 1000), error=str(e))
        ms = int((time.perf_counter() - t0) * 1000)
        version = body.get("version") if isinstance(body, dict) else None
        ok = not isinstance(body, dict) or body.get("status", "ok") in ("ok", "healthy", "UP", "up")
        return Health("ok" if ok else "error", ms, version, None if ok else f"status: {body.get('status')}")


class RicModelV1:
    """The copilot's own contract: self-describing (the descriptor carries the input schema and model card)."""

    protocol = CONTRACT

    def __init__(self, url: str, headers: dict, timeout_ms: int = 20000, transport=None):
        self.http = _Http(url, headers, timeout_ms, transport)

    async def describe(self) -> dict | None:
        d = await self.http.call("GET", "")
        if not isinstance(d, dict) or d.get("contract") != CONTRACT:
            raise ModelError(f"The endpoint did not return a {CONTRACT} descriptor (\"contract\": \"{CONTRACT}\").")
        return d

    async def health(self) -> Health:
        return await self.http.timed_health("/health")

    async def predict(self, inputs: dict, request_id: str = "") -> ModelResult:
        t0 = time.perf_counter()
        body = await self.http.call("POST", "/predict", {"inputs": inputs, "request_id": request_id or None})
        if not isinstance(body, dict):
            raise ModelError("The model's answer must be a JSON object.")
        cols, rows, truncated = normalise_table(body.get("columns"), body.get("rows") or [])
        listed = lambda k: [str(x) for x in body.get(k) or [] if x][:12]  # noqa: E731
        return ModelResult(version=str(body.get("version") or ""), title=str(body.get("title") or "")[:200],
                           columns=cols, rows=rows, truncated=truncated,
                           summary={str(k): _scalar(v) for k, v in (body.get("summary") or {}).items()},
                           assumptions=listed("assumptions"), warnings=listed("warnings"),
                           interval=body.get("interval"), duration_ms=int((time.perf_counter() - t0) * 1000))


class MlflowInvocations:
    """MLflow scoring server / Databricks Model Serving. No descriptor: the admin enters the input schema."""

    protocol = "mlflow-invocations"

    def __init__(self, url: str, headers: dict, timeout_ms: int = 20000, transport=None):
        self.http = _Http(url, headers, timeout_ms, transport)

    async def describe(self) -> dict | None:
        return None

    async def health(self) -> Health:
        return await self.http.timed_health("/ping")

    async def predict(self, inputs: dict, request_id: str = "") -> ModelResult:
        t0 = time.perf_counter()
        body = await self.http.call("POST", "/invocations", {"inputs": inputs})
        preds = body.get("predictions") if isinstance(body, dict) and "predictions" in body else body
        if isinstance(preds, dict):                              # columnar {"col": [...]} or a single record
            if all(isinstance(v, list) for v in preds.values()):
                n = max((len(v) for v in preds.values()), default=0)
                preds = [{k: (v[i] if i < len(v) else None) for k, v in preds.items()} for i in range(n)]
            else:
                preds = [preds]
        if not isinstance(preds, list):
            preds = [preds]
        rows = [p if isinstance(p, dict) else {"prediction": p} for p in preds]
        cols, rows, truncated = normalise_table(None, rows)
        return ModelResult(version="", title="", columns=cols, rows=rows, truncated=truncated,
                           duration_ms=int((time.perf_counter() - t0) * 1000))


PROTOCOLS = {RicModelV1.protocol: RicModelV1, MlflowInvocations.protocol: MlflowInvocations}


def client_for(model: dict, transport: httpx.AsyncBaseTransport | None = None):
    """The adapter for a registered model (a row of app.models, or registration fields)."""
    cls = PROTOCOLS.get(model.get("protocol") or CONTRACT)
    if cls is None:
        raise ModelError(f"Unsupported protocol '{model.get('protocol')}'. Supported: {', '.join(PROTOCOLS)}.")
    return cls(model["endpoint_url"], auth_headers(model.get("auth_secret_ref")),
               int(model.get("timeout_ms") or 20000), transport)
