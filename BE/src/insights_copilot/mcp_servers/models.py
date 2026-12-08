"""MCP server `models`: runs the predictive models registered for the caller's persona (forecasts, what-ifs).

    Scenario Analyst (A2A) ──MCP──► list_models      enabled models granted to the user's persona, with inputs
                                    describe_model   a model's card: training data, fit, limitations
                                    run_model        validate inputs ─► fill / check the data scope ─► call the
                                                     endpoint (predictive/clients.py) ─► table + summary +
                                                     assumptions, cited as a model source [M#]

The registry (app.models) is read on every call, so enabling, disabling or re-granting a model on the admin screen
applies to the next question. The user and persona come from the trusted headers set by the API, never from the
LLM; a scope unit outside the user's access is refused before the model is called.

Run:  uv run python -m insights_copilot.mcp_servers.models      (http://127.0.0.1:8105/mcp)
"""

from __future__ import annotations

import uuid
from typing import Any

from insights_copilot import observability as obs
from insights_copilot.mcp_servers.common import (
    Context,
    caller,
    describe,
    new_server,
    pools,
    profile_text,
    result_title,
    serve,
    settings,
)
from insights_copilot.predictive.clients import ModelError, client_for
from insights_copilot.predictive.contract import (
    ContractError,
    ScopeError,
    prepare_inputs,
    schema_brief,
)
from insights_copilot.predictive.repository import ModelRegistry

mcp = new_server("models", instructions=(
    "Run the organisation's registered predictive models: forecasts and what-if scenarios. list_models shows what "
    "this user may run and each model's inputs; run_model returns the model's estimate as a citable table."))


def registry(ctx: Context) -> ModelRegistry:
    return ModelRegistry(pools(ctx).meta)


async def _available(ctx: Context) -> tuple[Any, dict[str, dict]]:
    scope = await caller(ctx)
    models = await registry(ctx).available_for_user(scope.user_id, scope.persona)
    return scope, {m["model_key"]: m for m in models}


def _card(m: dict, full: bool = False) -> dict:
    d = m.get("descriptor") or {}
    out = {"model_key": m["model_key"], "name": m["name"], "kind": m["kind"], "version": m.get("model_version"),
           "description": m["description"], "inputs": schema_brief(m["input_schema"]),
           "scope_input": m.get("scope_input"), "examples": m.get("examples") or [],
           "limitations": d.get("limitations") or []}
    if t := d.get("training"):
        out["trained_on"] = {k: t[k] for k in ("data", "period") if k in t}
    if full:
        out["input_schema"] = m["input_schema"]
        out["training"] = d.get("training")
        out["outputs"] = (d.get("outputs") or {}).get("columns")
    return out


@mcp.tool(title="Models")
async def list_models(ctx: Context) -> dict:
    """The predictive models this user may run: what each answers, its inputs (name, type, range, default), examples
    of questions and its limitations."""
    scope, models = await _available(ctx)
    obs.annotate({"models.available": ",".join(models)})
    return {"models": [_card(m) for m in models.values()], "data_scope": list(scope.scope_ids),
            "note": profile_text("Leave a model's scope input out unless the user names {units}; it defaults to the "
                                 "user's access.") if models else "No predictive models are available to this user."}


@mcp.tool(title="Model details")
async def describe_model(ctx: Context, model_key: str) -> dict:
    """A model's full card: input JSON Schema, output columns, training data and period, fit metrics, limitations."""
    _, models = await _available(ctx)
    if model_key not in models:
        raise ValueError(f"No model '{model_key}' is available to this user. Available: {', '.join(models) or 'none'}.")
    return _card(models[model_key], full=True)


@mcp.tool(title="Model run")
@describe
async def run_model(ctx: Context, model_key: str, inputs: dict[str, Any], purpose: str) -> dict:
    """Run a model with inputs that follow its input schema (see list_models). `purpose`: what this run answers, as
    a short title, e.g. {example:model_title}. Returns the estimate table, a summary, the model's
    assumptions and warnings, and a citation id."""
    scope, models = await _available(ctx)
    m = models.get(model_key)
    if not m:
        raise ValueError(f"No model '{model_key}' is available to this user. Available: {', '.join(models) or 'none'}.")
    try:
        sent = prepare_inputs(m, inputs, scope.scope_ids)
    except ScopeError as e:
        raise PermissionError(str(e)) from None
    except ContractError as e:
        raise ValueError(str(e)) from None
    request_id = uuid.uuid4().hex
    obs.annotate({"model.key": model_key, "model.protocol": m["protocol"], "model.endpoint": m["endpoint_url"],
                  "model.request_id": request_id})
    try:
        res = await client_for(m).predict(sent, request_id)
    except ModelError as e:
        if e.status and 400 <= e.status < 500:
            raise ValueError(f"The model rejected the inputs: {e}") from None
        raise RuntimeError(f"The model '{m['name']}' is unavailable: {e}") from None
    version = res.version or m.get("model_version") or ""
    obs.annotate({"model.version": version, "model.rows": len(res.rows), "model.ms": res.duration_ms})
    title = result_title(purpose) if purpose else (res.title or m["name"])
    citation = {"kind": "model", "title": title, "model_key": model_key, "model_name": m["name"],
                "model_kind": m["kind"], "model_version": version, "inputs": sent, "row_count": len(res.rows),
                "scope": [s for s in sent.get(m.get("scope_input") or "", []) if isinstance(s, str)]
                if m.get("scope_input") else list(scope.scope_ids),
                "summary": res.summary, "assumptions": res.assumptions, "warnings": res.warnings,
                "interval": res.interval, "model_title": res.title, "request_id": request_id}
    return {"citation": citation, "model": {"key": model_key, "name": m["name"], "version": version},
            "title": res.title, "columns": res.columns, "rows": res.rows, "row_count": len(res.rows),
            "truncated": res.truncated, "summary": res.summary, "assumptions": res.assumptions,
            "warnings": res.warnings, "interval": res.interval, "inputs_used": sent}


def main() -> None:
    serve(mcp, settings().mcp_models_port)


if __name__ == "__main__":
    main()

