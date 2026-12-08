# Quickstart

Run the whole stack on your machine: infrastructure in Docker, the backend services and the UI as local
processes. Plan for about ten minutes the first time (most of it is dependency installs and loading data).

## Prerequisites

| Tool | Version | Why |
|---|---|---|
| [Docker](https://docs.docker.com/get-docker/) with Compose | recent | Postgres + pgvector, Redis, MLflow, an S3-compatible object store |
| [uv](https://docs.astral.sh/uv/) | 0.12+ | Python environment and dependencies (Python 3.12 is installed by uv if missing) |
| [Node.js](https://nodejs.org/) | 22+ | the React UI (Vite) |
| `make` | any | every command below is a `make` target |
| An LLM gateway key | | the app calls an OpenAI-compatible gateway (`LLM_BASE_URL`, `LLM_GATEWAY_API_KEY`) |

Optional: `tmux` and `cloudflared` (only for `make share`).

## 1. Set up

```bash
git clone <repo-url> && cd retail-insights-copilot
make setup
```

`make setup` creates `.env` from `.env.example` and installs the Python (uv) and Node dependencies. Open
`.env` and set at least:

- `POSTGRES_PASSWORD`, `POSTGRES_AGENT_PASSWORD`: any local passwords.
- `INTERNAL_SERVICE_TOKEN`: a long random string (services present it to each other).
- `LLM_GATEWAY_API_KEY`: your gateway key.

Every other setting has a working local default. All of them are listed in {doc}`../reference/environment`.

## 2. Start infrastructure and load data

```bash
make infra db
```

- `make infra` starts the containers and waits until they are healthy: Postgres on `:5433`, Redis on `:6380`,
  MLflow on `:5050` and the object store on `:9000`.
- `make db` loads the tenant data and knowledge base (with embeddings, so it calls the gateway), applies the
  row-level security policies, migrates and seeds the `app` schema, and registers the prompt templates in
  MLflow.

## 3. Run it

```bash
make up
```

This starts every backend service (MCP servers, A2A agents, the reference model host and the API) and the UI
dev server, all in one terminal. Ctrl-C stops them. Open <http://localhost:5173>.

Seeded users need a password before they can sign in:

```bash
make set-password U=platform.admin
```

The seeded users and their personas come from the use-case seed data (the pack's `security/` and `seed/`).

## 4. Check it works

```bash
make status                                         # containers, every service port, API health
make chat Q="Which areas need my attention?"        # one chat turn from the terminal
make mlflow                                         # the trace of that turn, across every service
```

## Where everything runs

| Port | Service |
|---|---|
| 5173 | UI (Vite dev server, proxies `/api` to the API) |
| 8010 | API (FastAPI): sessions, chats, SSE turns, admin |
| 8101 to 8106 | MCP servers: tenant data, knowledge, user documents, outputs, models, diagnostics |
| 9101 to 9107 | A2A specialist agents |
| 8201 | reference model host (stands in for externally hosted models) |
| 5433 / 6380 / 5050 / 9000 | Postgres / Redis / MLflow / object store |

`BE/scripts/run_backend.py` holds the authoritative list; {doc}`../architecture/index` explains how they
connect.

## Troubleshooting

`Ports already in use`
: Something from an earlier run is still listening. `make stop` stops this repo's processes; `make status`
  shows which ports are taken.

Answers fail with a 401 from the gateway
: Check `LLM_GATEWAY_API_KEY`. Running agents keep the key they started with, so restart the backend after
  changing it.

The UI loads but every answer is generic or prompts look wrong
: Prompts are served from MLflow. Run `make prompts`; if MLflow is down the app falls back to the bundled
  templates and the trace shows `source: bundled`.

Changed the pack's `usecase.yaml` but nothing changed
: Prompt variables are cached per signed-in user. Flush session contexts on the admin screen, or sign in again.

Next: {doc}`daily-workflow`.
