# Predictive model contract (`ric-model/v1`)

How to serve a forecasting or what-if model so the copilot can use it. The model runs wherever you host it (a
model-serving platform, a container, a partner API). The copilot never loads model files. An admin registers the
model's **endpoint URL** on the governance screen (**Models** tab), grants it to personas and switches it on. From
then on, the Scenario Analyst agent calls it whenever a user with one of those personas asks a question the model
answers.

```
user question ─► orchestrator ─► Scenario Analyst ─► models MCP server ──HTTP──► your endpoint
                                                       │ registry: enabled? granted to this persona?
                                                       │ inputs valid against your schema?
                                                       │ data scope filled / checked (user's stores only)
                                                       ◄── table + summary + assumptions ── [M1] in the answer
```

An endpoint has three routes, all relative to the URL the admin registers:

| Route | Purpose |
|---|---|
| `GET {url}` | **Descriptor**: what the model is, its inputs (JSON Schema) and its model card |
| `GET {url}/health` | Liveness and the version currently served |
| `POST {url}/predict` | Run the model on one scenario |

All bodies are JSON. Use HTTPS outside a local network.

## Descriptor: `GET {url}`

```json
{
  "contract": "ric-model/v1",
  "key": "labor-scenario",
  "name": "Labor hours what-if",
  "kind": "simulation",
  "version": "1.0.0",
  "description": "Estimates what a change in labor hours does to labor cost, ... per average week.",
  "inputs": {
    "type": "object",
    "additionalProperties": false,
    "required": ["labor_change_pct"],
    "properties": {
      "store_ids":        {"type": "array", "items": {"type": "string"}, "description": "Stores in the scenario"},
      "labor_change_pct": {"type": "number", "minimum": -50, "maximum": 50, "description": "-10 = cut hours by 10%"},
      "days":             {"type": "string", "enum": ["all", "weekdays", "weekends"], "default": "all"}
    }
  },
  "scope_input": "store_ids",
  "outputs": {"columns": [{"name": "metric", "type": "string", "description": "..."}]},
  "examples": ["What if we cut weekday labor hours by 10%?"],
  "training": {"data": "daily store traffic and labor hours", "period": "fiscal weeks 27-39 (...)",
               "fitted_at": "2026-12-01T05:00:00+00:00", "metrics": {"elasticity": 0.005, "r2": 0.88}},
  "limitations": ["Traffic and average transaction value are held constant."]
}
```

| Field | Required | Notes |
|---|---|---|
| `contract` | yes | Exactly `ric-model/v1` |
| `key` | yes | Stable id, lowercase letters, digits, `-` or `_`. It is how agents name the model |
| `name`, `description` | yes | The agent reads the description to decide whether the model fits a question. Say what it estimates, compared with what, and per which period |
| `kind` | yes | `forecast`, `simulation` or `other` |
| `version` | yes | Report a new version whenever the model or its training changes. The copilot logs when an endpoint starts reporting a different version than the one registered |
| `inputs` | yes | JSON Schema of an object. Every call is validated against it before it is sent. Use `minimum`/`maximum`, `enum`, `default` and good `description`s: the agent maps questions onto them |
| `scope_input` | no | The input that takes the caller's data scope (store ids). The copilot fills it with the user's stores when the question doesn't name any, and refuses stores outside the user's access, so your model only ever sees stores the user may see |
| `outputs`, `examples`, `training`, `limitations` | no, recommended | Shown to admins as the model card. `examples` and `limitations` also go to the agent |

## Health: `GET {url}/health`

```json
{"status": "ok", "version": "1.0.0"}
```

Any 2xx with `status` `ok` (or no `status`) is healthy. Admins can only switch a model on while it is healthy.

## Predict: `POST {url}/predict`

Request:

```json
{"inputs": {"labor_change_pct": -10, "days": "weekdays", "store_ids": ["S101"]}, "request_id": "9f1c..."}
```

Only the inputs and a request id are sent. No user identity and no conversation text leave the copilot.

Response:

```json
{
  "contract": "ric-model/v1",
  "version": "1.0.0",
  "title": "Labor hours -10% on weekdays: impact per week (S101)",
  "columns": ["scope", "metric", "unit", "baseline", "scenario", "change", "change_pct", "scenario_low", "scenario_high"],
  "rows": [
    {"scope": "S101", "metric": "Net sales per week", "unit": "usd", "baseline": 123286, "scenario": 123242,
     "change": -44, "change_pct": 0.0, "scenario_low": 122827, "scenario_high": 123660}
  ],
  "summary": {"net_sales_change_per_week": -44, "net_sales_change_low": -459, "net_sales_change_high": 374},
  "interval": 0.8,
  "assumptions": ["Baseline: actual fiscal weeks 36-39, shown per average week."],
  "warnings": []
}
```

| Field | Notes |
|---|---|
| `columns`, `rows` | **The result.** A flat table (rows of JSON scalars, at most 2,000 are kept). It becomes a citable source in the answer: users see it as a data card (table + chart) and can download it, and it can go into decks and spreadsheets |
| `title` | One line describing this run |
| `summary` | Headline numbers (flat key/value) |
| `interval` | Coverage of any low/high columns, e.g. `0.8` for 80% intervals |
| `assumptions` | What the estimate holds constant or assumes. The agent passes the important ones on to the user |
| `warnings` | Anything that should lower trust in this run, e.g. "the scenario is outside the range the model learned from". Warnings are always shown to the user |

Shape tables so they chart well:
- **Forecasts:** one row per period and series, with `type` = `actual` or `forecast`, and `lower` / `upper` on forecast rows.
- **What-ifs:** one row per metric, with `baseline`, `scenario`, `change`, `change_pct` and the scenario's low/high.

Errors: return `422` with `{"detail": "..."}` for inputs the model can't use (the agent reads the message and
corrects its inputs), and `5xx` for failures. The copilot applies the timeout registered for the model (default 20 s).

## Auth

If the endpoint needs a token, put it in an environment variable named `MODEL_*` on the copilot's servers (e.g.
`MODEL_HOST_TOKEN`) and pick that variable when registering. The copilot sends `Authorization: Bearer <token>`. The
registry stores only the variable's name, never the token, and only `MODEL_*` variables can be used.

## Other serving platforms

- **MLflow / Databricks model serving** (`mlflow-invocations`): `POST {url}/invocations` with `{"inputs": {...}}`,
  health at `GET {url}/ping`. These endpoints don't describe themselves, so the admin enters the name, kind, input
  schema and scope input when registering. `predictions` (a list of records, a list of values or a column dict) become
  the result table.
- **Anything else** (SageMaker, Azure ML, KServe, a partner API): add a protocol adapter in
  `BE/src/insights_copilot/predictive/clients.py` and list it in the `protocol` check of
  `BE/db/app/013_model_registry.sql`.

## Reference implementation

The retail pack's reference host (`usecases/retail/model_host/`) serves three models over this contract, fitted from the data when it starts (no pickled artefacts):

| Key | Kind | What it does |
|---|---|---|
| `sales-forecast` | forecast | Weekly net sales per store for the next 1-13 weeks: damped-trend exponential smoothing with 80% prediction intervals, backtested against a naive recent-average forecast |
| `labor-scenario` | simulation | A change in labor hours (all days, weekdays or weekends): labor cost, sales per labor hour, labor cost %, and conversion and sales through a staffing-coverage elasticity learned from daily data. It says so when the history shows no measurable effect, and warns outside the observed staffing range |
| `instock-scenario` | simulation | An out-of-stock target or change, overall or for one category: conversion, transactions and net sales through a within-store regression of conversion on the out-of-stock rate |

```bash
make models                                     # http://127.0.0.1:8201/models  (started by `make up` too)
curl -s http://127.0.0.1:8201/models/labor-scenario
curl -s -X POST http://127.0.0.1:8201/models/labor-scenario/predict -H 'content-type: application/json' \
     -d '{"inputs": {"labor_change_pct": -10, "days": "weekdays", "store_ids": ["S101"]}}'
```
