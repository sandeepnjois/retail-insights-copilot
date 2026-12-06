# Daily workflow

## Start and stop

```bash
make up          # infra + backend + UI, Ctrl-C stops the app (containers keep running)
make stop        # stop app processes started from this repo
make infra-down  # stop the containers too (data is kept)
```

`make backend`, `make frontend` and `make models` run one part on its own, in the foreground.

## What needs a restart

| You changed | Do this |
|---|---|
| UI code (`FE/src`) | nothing: Vite hot-reloads |
| API code (routers, chat service, orchestrator) | restart the backend (`make up` again) |
| An agent or an MCP server | restart the backend: each runs in its own process |
| `.env` | restart the backend |
| A prompt template in the repo | `make prompts-update`, then promote it (see {doc}`../how-to/change-a-prompt`) |
| `data/usecase.yaml` | flush session contexts on the admin screen, or sign in again |
| Seed data (personas, KPIs, models, driver trees) | `make db-app` |
| A new SQL migration | `make db-app` |
| Tenant CSVs or knowledge documents | `make db-tenant` |

## Test a backend change without restarting everything

Start a second API on another port. It uses the agents and MCP servers that are already running:

```bash
cd BE && uv run python -m uvicorn retail_insights_copilot.api.main:app --port 8019
```

Changes to agent or MCP server code still need a backend restart, because those run in their own processes.

## Before you push

```bash
cd BE && uv run pytest              # unit and contract tests; run without services
cd FE && npm run build && npm run lint
make docs-check                     # the docs build with warnings as errors (CI runs the same)
make eval-check                     # if you touched the eval set
```

## Useful commands while developing

```bash
make chat Q="..." USER_=<username>   # one turn from the terminal, printed with its sources
make mlflow                          # traces: every LLM call, tool call and MCP call of a turn
make psql / make redis-cli           # look at the data directly
make eval ARGS="--conversations CV03" # regression-test a few conversations against the eval set
```

All commands: {doc}`../reference/make`.
