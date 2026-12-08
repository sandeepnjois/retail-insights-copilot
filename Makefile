# Insights Copilot - developer commands
#
# The platform is use-case agnostic; the client's data, KPIs, knowledge, personas and wording come from a use-case
# pack in usecases/<name>/ (USECASE=<name> in .env, or the only pack there). See usecases/README.md.
#
# First time:   make setup        (env file, Python + Node deps)
#               make infra db     (Postgres + Redis + MLflow, load the pack's tenant data + knowledge, app schema, prompts)
# Every day:    make up           (infra + all backend services + UI; Ctrl-C stops the app)
#               make stop         (stop app processes; `make infra-down` stops containers too)
#
# `make help` lists everything.

SHELL := /bin/bash
.DEFAULT_GOAL := help

ROOT   := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
BE     := $(ROOT)/BE
FE     := $(ROOT)/FE
API    ?= http://127.0.0.1:8010
MLFLOW ?= http://127.0.0.1:5050
UI     ?= http://localhost:5173
USER_  ?=
Q      ?=
PACK   := $(if $(USECASE),$(ROOT)/usecases/$(USECASE),$(firstword $(patsubst %/usecase.yaml,%,$(wildcard $(ROOT)/usecases/*/usecase.yaml))))

# Process patterns for `make stop` (this repo's processes only; the old package name is matched too)
BE_PROCS := $(BE)/.venv/bin/python3 (scripts/run_backend.py|-m (retail_)?insights_copilot|-m model_host)
FE_PROCS := $(FE)/node_modules/.bin/vite

.PHONY: help setup env deps infra infra-down infra-reset db db-tenant db-app db-demo prompts prompts-update data validate \
        up share share-setup share-url share-stop set-password backend models frontend stop restart status health chat eval eval-check eval-dashboard mlflow storage ui-build docs docs-serve docs-check docs-db logs-db psql redis-cli clean test

help: ## Show this help
	@printf "\nInsights Copilot  (use case: $(notdir $(PACK)))\n\n"
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-13s\033[0m %s\n", $$1, $$2}'
	@printf "\nFirst run:  make setup && make infra db && make up\n\n"

# ---------------------------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------------------------
setup: env deps ## First-time setup: .env + Python (uv) + Node dependencies

env: ## Create .env from .env.example if missing (then fill in secrets)
	@if [ -f $(ROOT)/.env ]; then echo ".env exists"; else \
	  cp $(ROOT)/.env.example $(ROOT)/.env; \
	  echo "Created .env from .env.example - set POSTGRES_PASSWORD, POSTGRES_AGENT_PASSWORD,"; \
	  echo "INTERNAL_SERVICE_TOKEN and LLM_GATEWAY_API_KEY before continuing."; fi

deps: ## Install backend (uv) and frontend (npm) dependencies
	cd $(BE) && uv sync
	cd $(FE) && npm install

# ---------------------------------------------------------------------------------------------
# Infrastructure (Docker): Postgres 17 + pgvector on :5433, Redis on :6380, MLflow (agent traces) on :5050,
# S3-compatible object store for user uploads (RustFS) on :9000 (console :9001)
# ---------------------------------------------------------------------------------------------
infra: ## Start Postgres + Redis + MLflow + object store containers and wait until healthy
	cd $(ROOT) && docker compose up -d --wait

infra-down: ## Stop the containers (data is kept)
	cd $(ROOT) && docker compose down

infra-reset: ## Delete containers AND the data volumes (asks first); re-run `make db` after
	@read -p "This deletes all Postgres data (chat history) and uploaded files. Type 'yes' to continue: " a; \
	  [ "$$a" = "yes" ] && cd $(ROOT) && docker compose down -v || echo "Cancelled."

# ---------------------------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------------------------
db: db-tenant db-app prompts ## Load everything: tenant data + knowledge embeddings + RLS, app schema + seeds, prompts

db-tenant: ## (Re)load the tenant schema from the use-case pack: DDL, CSVs, knowledge base (embeddings), RLS + agent role
	cd $(BE) && uv run python scripts/load_tenant_data.py

db-app: ## Migrate + seed the app schema from the use-case pack (non-destructive; keeps chat history)
	cd $(BE) && uv run python scripts/load_app_data.py

db-demo: ## Same as db-app, plus (re)create the pack's demo conversations (seed/demo.py)
	cd $(BE) && uv run python scripts/load_app_data.py --demo

data: ## Regenerate the pack's synthetic CSV dataset, if it has a generator (scripts/generate_data.py), and validate it
	cd $(BE) && uv run python $(PACK)/scripts/generate_data.py && uv run python $(PACK)/scripts/validate_data.py

validate: ## The pack's integrity checks + KPI scorecard over its CSVs (scripts/validate_data.py)
	cd $(BE) && uv run python $(PACK)/scripts/validate_data.py

# ---------------------------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------------------------
up: infra ## Start infra, all backend services and the UI together (Ctrl-C stops the app)
	@$(MAKE) --no-print-directory stop >/dev/null 2>&1 || true
	@echo "Starting backend services and UI ... (Ctrl-C to stop)"
	@trap 'kill 0' INT TERM EXIT; \
	  (cd $(BE) && uv run python scripts/run_backend.py) & \
	  for i in $$(seq 1 120); do curl -sf $(API)/api/health >/dev/null && break; sleep 0.5; done; \
	  (cd $(FE) && npm run dev -- --clearScreen false) & \
	  sleep 2; printf "\n  UI      \033[1m$(UI)\033[0m  (admins: make set-password U=platform.admin)\n  API     $(API)/api/health\n  MLflow  $(MLFLOW)  (agent traces)\n\n"; \
	  wait

# ---------------------------------------------------------------------------------------------
# Sharing: a public link for colleagues, all inside one tmux session so it keeps running after you close the
# terminal. `caffeinate` keeps the Mac from idle-sleeping while it runs (a sleeping Mac is unreachable, tmux or
# not). Closing the lid still sleeps the Mac.
#   Fixed link:   SHARE_HOST=app.example.com in .env (a hostname on a domain in your Cloudflare account), then
#                 `make share-setup` once (Cloudflare sign-in, a named tunnel, the DNS record). From then on
#                 `make share` always serves https://<SHARE_HOST>.
#   Random link:  without SHARE_HOST (or before share-setup), a Cloudflare quick tunnel: a new
#                 *.trycloudflare.com address every time.
# The UI dev server and the voice WebSocket accept the tunnel's hostname through SHARE_HOSTS, set from SHARE_HOST.
# Needs: brew install tmux cloudflared
# ---------------------------------------------------------------------------------------------
SHARE_SESSION ?= copilot-share
SHARE_LOG     := $(ROOT)/.share-tunnel.log
SHARE_TUNNEL  ?= ric
SHARE_HOST    ?= $(shell grep -E '^SHARE_HOST=' $(ROOT)/.env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d "\"' ")
export SHARE_HOSTS ?= $(SHARE_HOST)
# Homebrew's tools, also from terminals that don't load ~/.zprofile (e.g. the VS Code terminal)
export PATH := $(PATH)$(if $(wildcard /opt/homebrew/bin),:/opt/homebrew/bin)
NAMED_TUNNEL   = [ -n "$(SHARE_HOST)" ] && [ -f "$(HOME)/.cloudflared/cert.pem" ] && cloudflared tunnel info $(SHARE_TUNNEL) >/dev/null 2>&1

share: ## Share the app: tmux session with the app + a Cloudflare tunnel; prints the public link
	@command -v tmux >/dev/null || { echo "tmux not found. Install it: brew install tmux"; exit 1; }
	@command -v cloudflared >/dev/null || { echo "cloudflared not found. Install it: brew install cloudflared"; exit 1; }
	@set -e; if tmux has-session -t $(SHARE_SESSION) 2>/dev/null; then \
	  echo "Already sharing (tmux session '$(SHARE_SESSION)')."; $(MAKE) --no-print-directory share-url; exit 0; fi; \
	: > $(SHARE_LOG); \
	if $(NAMED_TUNNEL); then \
	  tunnel="cloudflared tunnel run --url $(UI) $(SHARE_TUNNEL)"; ready='Registered tunnel connection'; \
	else \
	  [ -z "$(SHARE_HOST)" ] || echo "SHARE_HOST=$(SHARE_HOST) is set but its tunnel isn't ready: run make share-setup. Using a random link for now."; \
	  tunnel="cloudflared tunnel --url $(UI)"; ready='https://[a-z0-9-]+\.trycloudflare\.com'; \
	fi; \
	tmux new-session -d -s $(SHARE_SESSION) -n app -c $(ROOT) "caffeinate -ims $(MAKE) up"; \
	tmux set-option -t $(SHARE_SESSION) remain-on-exit on >/dev/null; \
	tmux new-window -t $(SHARE_SESSION) -n tunnel -c $(ROOT) \
	  "until curl -sf $(UI) >/dev/null; do sleep 1; done; $$tunnel 2>&1 | tee $(SHARE_LOG)"; \
	echo "Starting the app and the tunnel (about a minute on first start) ..."; \
	for i in $$(seq 1 240); do grep -Eq "$$ready" $(SHARE_LOG) 2>/dev/null && break; sleep 1; done; \
	$(MAKE) --no-print-directory share-url; \
	printf "  Watch / stop:  tmux attach -t $(SHARE_SESSION)   (Ctrl-b d to detach)  |  make share-stop\n\n"

share-setup: ## One-time setup of a fixed link for SHARE_HOST (in .env): Cloudflare sign-in, named tunnel, DNS record
	@command -v cloudflared >/dev/null || { echo "cloudflared not found. Install it: brew install cloudflared"; exit 1; }
	@[ -n "$(SHARE_HOST)" ] || { echo "Set SHARE_HOST in .env first, e.g. SHARE_HOST=app.example.com (on a domain in your Cloudflare account)."; exit 1; }
	@set -e; \
	if [ ! -f "$(HOME)/.cloudflared/cert.pem" ]; then \
	  echo "Opening Cloudflare in the browser: pick the domain of $(SHARE_HOST) and click Authorize ..."; \
	  cloudflared tunnel login; fi; \
	cloudflared tunnel info $(SHARE_TUNNEL) >/dev/null 2>&1 || cloudflared tunnel create $(SHARE_TUNNEL); \
	cloudflared tunnel route dns --overwrite-dns $(SHARE_TUNNEL) $(SHARE_HOST); \
	printf "\n  Done. From now on make share serves \033[1mhttps://$(SHARE_HOST)\033[0m\n"; \
	if tmux has-session -t $(SHARE_SESSION) 2>/dev/null; then printf "  Restart sharing to switch to it: make share-stop && make share\n"; fi; echo

share-url: ## Print the public link of a running `make share`
	@if [ -n "$(SHARE_HOST)" ] && grep -q 'Registered tunnel connection' $(SHARE_LOG) 2>/dev/null \
	     && ! grep -q 'trycloudflare\.com' $(SHARE_LOG); then \
	  printf "\n  Public link  \033[1mhttps://$(SHARE_HOST)\033[0m  (fixed)\n\n"; exit 0; fi; \
	url=$$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' $(SHARE_LOG) 2>/dev/null | tail -1); \
	if [ -n "$$url" ]; then printf "\n  Public link  \033[1m$$url\033[0m  (changes on every start)\n\n"; \
	else echo "No tunnel link yet. Check: tmux attach -t $(SHARE_SESSION)  (window 'tunnel')"; fi

share-stop: ## Stop sharing: close the tunnel, the app and the tmux session
	@tmux kill-session -t $(SHARE_SESSION) 2>/dev/null && echo "Tunnel closed." || echo "No share session running."
	@$(MAKE) --no-print-directory stop
	@: > $(SHARE_LOG)

backend: ## Run only the backend (MCP servers, A2A agents, the pack's reference model host, API) in the foreground
	cd $(BE) && uv run python scripts/run_backend.py

models: ## Run only the pack's reference model host (ric-model/v1) on :8201
	cd $(PACK) && $(BE)/.venv/bin/python -m model_host.server

frontend: ## Run only the UI dev server (Vite) in the foreground
	cd $(FE) && npm run dev

stop: ## Stop backend services and the UI dev server started from this repo
	-@pkill -f "$(BE_PROCS)" && echo "backend stopped" || echo "backend not running"
	-@pkill -f "$(FE_PROCS)" && echo "UI stopped" || echo "UI not running"

restart: stop ## Restart everything (same as `make up`)
	@$(MAKE) --no-print-directory up

status: ## Show containers, service ports and API health
	@cd $(ROOT) && docker compose ps --format '  {{.Name}}  {{.Status}}' 2>/dev/null || true
	@for p in 5050:mlflow 9000:obj-store 8101:mcp-tenant 8102:mcp-kb 8103:mcp-docs 8104:mcp-outputs 8105:mcp-models 8106:mcp-diag 8107:alerts 9101:a2a-data 9102:a2a-kb 9103:a2a-viz 9104:a2a-doc 9105:a2a-report 9106:a2a-scen 9107:a2a-diag 8010:api 5173:ui; do \
	  port=$${p%%:*}; name=$${p##*:}; \
	  if lsof -nP -iTCP:$$port -sTCP:LISTEN >/dev/null 2>&1; then s="\033[32mup\033[0m"; else s="\033[31mdown\033[0m"; fi; \
	  printf "  %-11s :%-5s $$s\n" $$name $$port; done
	@printf "  health      "; curl -s $(API)/api/health || echo "API not reachable"; echo

health: ## Call the API health endpoint
	@curl -s $(API)/api/health; echo

chat: ## Ask a question from the terminal: make chat Q="..." USER_=<username> (defaults: the pack's dev.user / dev.question)
	cd $(BE) && uv run python scripts/chat_cli.py $(if $(USER_),--user $(USER_)) "$(if $(Q),$(Q),$(shell cd $(BE) && uv run python -c "from insights_copilot.usecase import usecase; print((usecase().raw.get('dev') or {}).get('question', ''))"))"

eval: ## Regression eval vs the pack's answer key (eval/golden_set), tracked in MLflow: make eval ARGS="--conversations CV03,CV13"
	cd $(BE) && uv run python ../eval/run_regression.py $(ARGS)

eval-dashboard: ## Eval runs side by side (iterations, accuracy, cost, latency, per-question grid): make eval-dashboard ARGS="--campaign x"
	cd $(BE) && uv run python ../eval/dashboard.py --open $(ARGS)

eval-check: ## Check the eval set CSVs: structure, ground truth of the Very easy answers, coverage
	cd $(BE) && uv run python ../eval/eval_set.py --check --summary

set-password: ## Set a user's sign-in password: make set-password U=platform.admin
	@[ -n "$(U)" ] || { echo "Usage: make set-password U=<username>"; exit 1; }
	cd $(BE) && uv run python scripts/set_password.py $(U)

prompts: ## Register the generic agent prompts in the MLflow Prompt Registry (never overwrites UI edits)
	cd $(BE) && uv run python scripts/register_prompts.py

prompts-update: ## Add the repo's prompt templates as new MLflow versions where they differ (alias unchanged)
	cd $(BE) && uv run python scripts/register_prompts.py --update

mlflow: ## Open the MLflow UI (one trace per chat turn, across all agents and MCP servers)
	@curl -sf $(MLFLOW)/health >/dev/null || { echo "MLflow is not running - start it with: make infra"; exit 1; }
	open $(MLFLOW) 2>/dev/null || echo "MLflow UI: $(MLFLOW)"

mail: ## Start a local email inbox for alert emails (Mailpit: SMTP :1025, inbox http://127.0.0.1:8025) and open it
	cd $(ROOT) && docker compose --profile mail up -d mail
	@open http://127.0.0.1:8025 2>/dev/null || echo "Inbox: http://127.0.0.1:8025"

storage: ## Open the object store console (user uploads: bucket S3_UPLOADS_BUCKET)
	@open http://127.0.0.1:9001 2>/dev/null || echo "Object store console: http://127.0.0.1:9001"

# ---------------------------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------------------------
ui-build: ## Type-check and build the UI for production (FE/dist)
	cd $(FE) && npm run build

# Developer docs (Sphinx): docs/ -> docs/_build/html. API reference, settings, make targets, routes, scripts and
# source maps are generated from the code on every build; see docs/contributing/documentation.md.
DOCS_BUILD := cd $(BE) && uv run --group docs sphinx-build -b html --jobs auto ../docs ../docs/_build/html

docs: ## Build the developer docs (Sphinx) into docs/_build/html
	$(DOCS_BUILD)
	@printf "\n  Docs  \033[1mfile://$(ROOT)/docs/_build/html/index.html\033[0m\n\n"

docs-serve: ## Live-preview the developer docs at http://127.0.0.1:8000 (rebuilds on save)
	cd $(BE) && uv run --group docs sphinx-autobuild ../docs ../docs/_build/html --port 8000 \
	  --watch src --watch scripts --watch ../usecases --watch ../FE/src --watch ../README.md --watch ../Makefile \
	  --ignore "*/reference/api/*"

docs-check: ## Build the docs from scratch and fail on any warning (what CI runs)
	rm -rf $(ROOT)/docs/_build
	$(DOCS_BUILD) -W --keep-going

docs-db: ## Regenerate the database schema docs (usecases/<name>/docs/db) from the live database (tbls)
	cd $(ROOT) && scripts/gen_db_docs.sh

psql: ## Open psql in the Postgres container
	cd $(ROOT) && docker compose exec postgres sh -c 'psql -U $$POSTGRES_USER -d $$POSTGRES_DB'

redis-cli: ## Open redis-cli in the Redis container
	cd $(ROOT) && docker compose exec redis redis-cli

logs-db: ## Follow Postgres and Redis container logs
	cd $(ROOT) && docker compose logs -f

test: ## Platform tests + the active pack's tests (no services needed)
	cd $(BE) && uv run pytest -q tests $(wildcard $(PACK)/tests)

clean: ## Remove build outputs and caches (keeps .env, data and containers)
	rm -rf $(FE)/dist $(ROOT)/docs/_build
	find $(BE) -name __pycache__ -type d -prune -exec rm -rf {} +
