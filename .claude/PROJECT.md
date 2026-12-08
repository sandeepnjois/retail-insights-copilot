# Insights Copilot: project brief

A short brief for anyone (people or coding agents) starting work on this repo. It covers what the system is,
how a chat turn flows through it, and the conventions that aren't obvious from the code.
[README.md](../README.md) has the full detail of each feature; [ROADMAP.md](../ROADMAP.md) has what's planned.

## What it is
A use-case-agnostic, persona-aware chat assistant platform. People ask plain-language questions about their part of an
organisation's operational data and its knowledge documents (procedures, policies). Answers are grounded and cited, and
come with charts, tables, driver-tree diagnoses, model estimates and generated files. Users can also attach their own
files. An admin screen shows usage, costs and an MLflow trace of every turn.

**Platform vs use-case pack.** The platform (`BE/`, `FE/`, prompt templates, app schema, eval runner) names no domain.
Everything client-specific (tenant DDL + data, KPIs, knowledge documents, personas, users, driver trees, wording, theme,
eval set) is a pack in `usecases/<name>/`, selected with `USECASE`; its `usecase.yaml` **binding** maps the generic
concepts (scope unit, period, knowledge, app-DB columns) onto the tenant's data. See [usecases/README.md](../usecases/README.md).

The reference pack, `usecases/retail/`, is a synthetic retailer ("Cascade Ridge Outfitters", district D10, stores
S101–S104, fiscal 2026) with storylines built in. See [usecases/retail/data_dictionary.md](../usecases/retail/data_dictionary.md).

## How a turn flows
```
FE (React 19 + Vite, :5173)
  → API (FastAPI, :8010): POST a turn, stream SSE back
    → Copilot orchestrator (LangGraph, copilot/orchestrator.py): plans, calls specialists as tools
      → A2A specialist agents (LangGraph):
          data_analyst :9101   knowledge_advisor :9102   viz_designer :9103   document_analyst :9104
          report_builder :9105 (orchestrator tool `create_output`)
          scenario_analyst :9106 (only offered when the persona has an enabled model)
          diagnostic_analyst :9107 (why-questions; only offered when the persona has an enabled driver tree)
        → MCP servers:  tenant_data :8101 (governed KPIs + guarded SQL, Postgres RLS)
                        knowledge :8102 (pgvector + full-text over the knowledge documents, tenant.kb_*)
                        user_docs :8103 (uploaded files: search, read, DuckDB SQL over sheets)
                        outputs :8104 (documents, decks, spreadsheets, infographics, images)
                        models :8105 (registered predictive models) ──HTTP──► model endpoints (hosted elsewhere;
                                                                            a pack's reference host :8201)
                        diagnostics :8106 (KPI driver trees: the deterministic walk, under RLS)
      → orchestrator tools set_alert / edit_alert / change_alert (alerts/; no agent): alerts in the user's words
  alert scheduler :8107 (alerts/worker.py, its own process; port = /health): checks due alerts via tenant_data run_kpi +
                         diagnostics diagnose (as the owner), delivers email / chat webhooks
```
- Infrastructure (docker compose): Postgres 17 + pgvector on :5433, Redis on :6380, MLflow on 127.0.0.1:5050
  and RustFS (S3-compatible, not MinIO) on :9000.
- The LLM is reached through an OpenAI-compatible gateway (llmgateway.io). `LLM_MODEL_ID` in `.env` is the default
  model; each person picks another in Settings > Answers (`user_preferences.chat_model`) from the catalog
  `BE/config/chat_models.yaml` (built by `scripts/sync_chat_models.py`, tool-calling checked). The turn's model is a contextvar
  (`llm.use_model` / `active_model`), set by the chat service and by each agent from the A2A metadata `llm_model`;
  `chat_model()` uses it. Read `active_model()`, not `settings().llm_model`, in turn code.
- SSE events a turn emits: `agent.step`, `steer.applied` (`{texts}`), `answer.delta`, `chart` (`{chart, sources}`), `diagnosis` (`{source}`), `file` (`{file}`), `alert` (`{alert}`: card), `answer.completed`
  (or `turn.cancelled` when the user presses Stop: `POST /api/conversations/{id}/stop`; the partial answer is saved as
  status `cancelled` and A2A agents get `tasks/cancel`),
  `suggestions` (an empty list when follow-ups are skipped) and `done`.

- Steering: `POST /api/conversations/{id}/steer` adds a note to the running turn (in-process inbox, or the Redis list
  `conv:{id}:steer` from another worker); the orchestrator's copilot node takes notes before each LLM call and goes
  round once more if one arrives during the final answer. The FE queues questions typed during a turn and sends
  the ones never applied as the next question.
- KPI definitions: the orchestrator's own `lookup_kpis` tool (no agent) reads `ChatRepository.kpi_definitions`; one
  `kpi_catalog` source, never the internal KPI codes.

## Key concepts
- **Use-case pack.** `insights_copilot/usecase.py` loads the pack (`usecase()`): `.scope` (table, id / name / group
  columns, words), `.period` (column, calendar, loaded range), `.knowledge`, `.app_columns`, `.tenant`, `.data`, `.ui`,
  `.describe(text)` (fills `{units}`, `{period}`, `{example:x}` in MCP tool descriptions). A user's data scope travels as
  generic items `{id, name, group_id, group_name, attrs}` (`user["scope"]`; the agent-facing user carries the ids);
  `security/scope.py` has `scope_items()` / `all_scope_ids()`. RLS contract: the platform sets `app.allowed_scope`,
  `app.access_level`, `app.persona`; pack policies use `tenant.allowed_scope()`. The web app reads `GET /api/usecase`
  (`FE/src/usecase.ts`: `uc`, `w()`, `scopeText()`, `personaTone()`, `money()`).
- **Citations.** Ids are `D` for data results, `S` for knowledge-document sections (kind `knowledge`, `doc_id`), `U` for uploaded files and `M` for model
  estimates (forecasts, what-ifs; never presented as actuals). The prefixes live in `CITE_PREFIXES` (orchestrator) and
  the FE `Markdown.tsx` regex. Agents running
  in parallel reserve id ranges (D1, D101, …), and `renumber_citations` compacts them at the end of the turn.
  The FE shows a chip with a hover tooltip and a Sources panel.
- **Data cards.** Cited results become chart or table cards, at most `MAX_DATA_CARDS` (3) per answer. Charts
  come first.
- **Charts.** viz_designer writes Vega-Lite; `agents/vizspec.py` validates it (data by name only, real
  fields, one y-axis). The FE attaches the real rows. [FE/src/chartLayout.ts](../FE/src/chartLayout.ts) fits the
  spec to its container: width, category labels (never silently dropped), legends and multi-panel charts.
  viz_designer may decline ("No chart needed").
- **Conversation context.** Postgres `app.messages` is the source of truth. Redis keeps a hot window of the
  last 5 messages, and assistant entries carry their `sources` (rows capped). A follow-up that those sources
  fully answer is answered without calling agents (the `orchestrator_prior_data` prompt).
- **Prompts.** All prompts are generic `{{var}}` templates in the MLflow Prompt Registry
  (`copilot.<name>@production`), with fallbacks in `BE/src/insights_copilot/prompts/templates/`.
  Domain values come from the pack's `usecase.yaml` and persona seed. At sign-in they're put
  into a Redis session context and passed to agents as `prompt_vars`.
- **Answer cache and verified queries.** A repeated first question in the same scope is served from cache.
  Approved, parameterised SQL is reused by the Data Analyst. See the README sections on both.
- **Generated outputs.** The Report Builder writes a format-neutral document model (`outputs/model.py`); the
  outputs MCP server checks it against the conversation (sources by id, numbers the user has seen) and renders
  DOCX / PDF / MD / PPTX / XLSX / CSV / PNG (`outputs/render_*.py`). Material = the user's saved messages + this
  turn's sources staged in Redis (`outputs:turn:{message_id}`). Format guidance = `skill_*` registry prompts read
  on demand. Brand = `outputs.brand` in the pack's usecase.yaml. Files: object store + `app.generated_files`, `/api/outputs`.
- **Predictive models.** Hosted outside the app, registered by admins in `app.models` (endpoint, protocol, input JSON
  Schema, scope input, personas, enabled). `predictive/`: protocol adapters (`ric-model/v1`, `mlflow-invocations`),
  contract checks (schema validation, the user's scope units fill/refuse the scope input), repository, `/api/admin/models`.
  The `models` MCP server reads the registry on every call. Contract: [docs/model-contract.md](../docs/model-contract.md).
  A pack may ship a reference host (`usecases/<name>/model_host/`, never imports the app; the pack's test enforces it),
  seeded from the pack's `seed/models.yaml`.
- **Settings.** `app.user_preferences` (migrations 001 + 016) via `accounts/preferences.py`; API `GET`/`PUT
  /api/me/settings` (`accounts/settings_router.py`); FE `settings.ts` (store, applies `data-theme/density/font/size`
  on `<html>`) + `components/SettingsPanel.tsx`. Personal settings live on the ACCOUNT row (follow the person into
  every workspace); `focus_scope` (default focus: one item of the data scope) on the WORKSPACE row. Prompts get `{{user_preferences}}` (end of
  `orchestrator.md`); the default focus is applied in code by `with_focus` in the orchestrator (`scope_wide_terms` in
  the pack's usecase.yaml). `fingerprint()` of answer-shaping settings is appended to the answer-cache `scope_key`. Voice
  endpoints read the voice / language; dark mode is `useDarkMode()` (follows the setting). Saving clears the person's
  session contexts.
- **Driver trees (diagnostics).** Why-questions go to the Diagnostic Analyst, which walks a governed tree
  (the pack's `driver_trees/*.yaml` → `app.driver_trees`, migration 015; schema `diagnostics/tree.py`; a source's
  `period` / `scope` columns default to the binding). The walk is
  deterministic (`diagnostics/engine.py`: LMDI for multiplicative nodes, mix/rate for ratios, segment drills with
  hotspots, root causes with confidence); the engine only gets a tree, a `run(sql)` callable and `Words` (the pack's
  period / unit names, `diagnostics/repository.usecase_words()`), so tests run it on DuckDB. The result is one `kind: diagnosis` citation carrying the whole walk in `tree` (drawn by
  `FE/src/components/Diagnosis.tsx` + lazy `DriverTreeCanvas.tsx`, React Flow), plus `driver_segments` evidence
  tables. A diagnosis is never a data card or a chart; the Redis window keeps its node table, not the tree.
  Seeded trees follow their file on `make db-app` until an admin edits one (origin `admin`). Admin: Driver trees tab,
  `/api/admin/driver-trees` (validate = schema + SQL guard + LIMIT 0 dry run).
- **Alerts.** `alerts/`: `rules.py` (AlertSpec = the chat tool's args and the form; `compile_rule` against the governed
  KPI and the owner's units; windows of the latest complete periods; `next_run` in the owner's timezone; quiet hours),
  `engine.py` (evaluate `run_kpi` results: each unit or the rollup; above/below/status/rises/falls), `sources.py`
  (KpiSource over MCP: `run_kpi` with `scope_ids` narrowing, `list_driver_trees` + `diagnose`), `notify.py` (Notifier
  port: SMTP email, chat webhooks with a host allow list; Teams = Adaptive Card), `service.py` (create/edit/check/deliver,
  chat hooks), `worker.py` (Scheduler port + the scheduler process, Redis heartbeat `alerts:scheduler`), `router.py`
  (`/api/alerts*`, `/api/admin/alerts*`). Tables `app.alert_rules / alert_events / alert_deliveries / alert_audit`
  (migration 020, generic `scope_ids`); notification settings on the ACCOUNT row of `app.user_preferences`
  (`alert_email`, `alert_chat_webhook` (returned masked), quiet hours). Rules belong to the WORKSPACE (its scope); access
  is resolved again on every check. Events dedupe on (rule version, period window, breaching units). Prompt: registry
  `orchestrator_alerts` ({{alert_kpis}}, {{alert_list}}). Turns that set alerts are never answer-cached. FE: bell +
  `AlertsPanel.tsx`, `AlertCard.tsx`, `alerts.ts`, Settings > Notifications, admin `AlertsTab.tsx`.
- **Voice.** Read-aloud: `/api/voice/speak` (TTS_MODEL_ID default `gemini-3.8-flash-lite-tts`, voice Leda, WAV; style
  from `TTS_INSTRUCTIONS`). Voice mode: WebSocket `/api/voice/live` (`api/voice_live.py`) relays the browser's mic to the
  gateway's realtime API (`VOICE_AGENT_MODEL`, default `grok-voice-3-0`), used only to transcribe and to read text.
  The browser posts each transcript through ChatView's normal `send()` and feeds the streaming answer to a
  `SpeechFeed` (`FE/src/liveVoice.ts`), which sends each finished sentence back to be read verbatim. Calls are logged
  in `app.voice_sessions`, charged as ledger kind `voice`. Prompt: registry `voice_agent` (reading instructions).
  The Vite proxy needs `ws: true` for it.
- **Accounts.** Cookie sessions (`accounts/`), profiles (the pack's seeded persona users) and daily credits. Usage
  is priced via `LLM_PRICING`.
- **Tracing.** One MLflow trace per turn, with explicit spans across the API, agents and MCP servers
  (`observability.py`). Eval runs are logged to their own MLflow experiment.

## Repo map (where things live)
| Path | What |
|---|---|
| `BE/src/insights_copilot/api/main.py` | FastAPI app and routes |
| `.../chat/` | one turn (`service.py`), Postgres repository, Redis context window, answer cache, follow-ups |
| `.../copilot/orchestrator.py` | orchestrator: tools, prior-data reuse, data cards, citation renumbering |
| `.../agents/` | A2A specialists, `vizspec.py` (chart validation) |
| `.../mcp_servers/` | MCP servers; `common.py` has shared helpers (e.g. `result_title`) |
| `.../usecase.py` | the use-case pack: profile, binding, words, UI config |
| `.../prompts/` | registry client, templates, session context |
| `.../outputs/` | generated files: document model, checks, renderers, repository, `/api/outputs` router |
| `.../predictive/` | model registry: protocol adapters, contract checks, repository, admin router |
| `.../alerts/` | alerts: rules, evaluation, notifiers, service, scheduler process, API |
| `.../diagnostics/` | driver trees: definition schema, the walk, registry, admin router (trees live in the pack) |
| `.../accounts/`, `admin/`, `verified/`, `uploads/`, `security/` | sign-in and credits, governance API, verified SQL, user files, service auth and SQL guard |
| `.../llm.py`, `observability.py` | LLM client (incl. `repair_tool_names`), tracing |
| `BE/db/tenant`, `BE/db/app` | platform SQL: tenant schema + scope contract + knowledge base; app schema migrations |
| `usecases/<name>/` | a use-case pack (see usecases/README.md); `usecases/retail/` is the reference pack |
| `BE/scripts/` | loaders, `run_backend.py`, `register_prompts.py`, `chat_cli.py` |
| `FE/src/components/` | chat UI: `ChatView`, `MessageItem`, `Chart`, `DataTable`, `Sources`, `CiteChip`, `Outputs` (file cards, library tab), `admin/` (incl. `ModelsTab`) |
| `docs/` | developer docs (Sphinx + MyST): hand-written guides, generated reference (`_ext/repo_docs.py`), API reference from the source (sphinx-autoapi); the pack's `docs/db` = tbls schema site |
| `eval/` | the eval runner: `eval_set.py`, `run_regression.py`, `judge.py` (`make eval`), `dashboard.py` (`make eval-dashboard`); the set itself is the pack's `eval/golden_set/*.csv` (questions, scenarios, difficulty, users, reference; Very easy rows carry exact outputs, `make eval-check`) (+ `fixtures/`, `eval_config.yaml` users, `judge_context.md`) |

## Commands
```bash
make setup && make infra db && make up   # first run; `make help` lists everything
make status | make stop | make chat Q="..." USER_=<username>   # defaults: the pack's dev.user / dev.question
make test             # platform tests + the active pack's tests (no services)
make prompts          # register prompts (never overwrites UI edits)
make prompts-update   # repo templates → new MLflow versions where they differ (alias unchanged)
cd BE && uv run python scripts/register_prompts.py --update --promote   # …and move @production to them
cd BE && uv run python scripts/register_prompts.py --update --promote --only diagnostic_analyst   # just one prompt
make eval ARGS="--conversations CV03,CV13"
cd FE && npm run build && npm run lint   # tsc + vite build; lint is oxlint (no ESLint config)
```
Seeded users come from the pack (retail: `daniel.okafor` store manager S101, `laura.mitchell` district manager
S101–S104, `platform.admin`).

## Conventions
- **Generic core.** Never put client, industry or persona text, tables or columns in platform code, prompt templates
  or the UI. Read them from the pack (`usecase()`, `uc`); add a binding field or a template variable when something new
  is needed. `tests/test_usecase_agnostic.py` checks every pack's `leak_terms`; platform tests use the non-retail
  fixture pack `BE/tests/fixtures/clinics/`. Prompt edits in the repo only
  reach the running app after they're registered and promoted in MLflow.
- **Presentation belongs to the app.** The model chooses what to chart; the theme (`chartTheme.ts`) and
  `chartLayout.ts` decide colours, sizing and labels. `vizspec.py` strips literal colours.
- **New infrastructure goes behind an interface (port), not a vendor SDK in core logic.** The ports &
  adapters refactor is on branch `feature/ports-adapters` and isn't merged; don't assume `ports/` exists on
  other branches.
- **Docs.** Keep README.md and ROADMAP.md product-focused and current when behaviour changes. The developer docs
  (Sphinx, `docs/`, `make docs`) are mostly generated from the code: every new module needs a docstring (why it
  exists, how data flows), every new `FE/src` file a header comment, every new setting a commented line in
  `.env.example`, every new make target a `## help` comment. `BE/tests/test_docs.py` enforces these and ratchets
  undocumented public functions down. Update `docs/architecture/` or `docs/how-to/` when the design or the way
  to extend it changes; run `make docs-check` (CI runs it with warnings as errors).
- **Secrets.** `.env` is git-ignored; `.env.example` holds placeholders only.

## Gotchas
- Gateway: for Anthropic models, streamed tool-call names can arrive repeated (fixed by `repair_tool_names`),
  and JSON mode (`response_format`) is unsupported. A 401 with `api_key_usage_limit_exceeded` is a per-key
  usage cap, not account credit. Running agents keep the old key until the backend restarts.
- Model ids: use them without a provider prefix (e.g. `openai/gpt-4.1-nano` returns 410).
- Testing a backend change without touching the running app: start a second API with
  `uv run python -m uvicorn insights_copilot.api.main:app --port 8019`. It uses the running agents.
  Changes in agent or MCP code need a backend restart. For a full isolated check, run `scripts/run_backend.py` with
  every `*_PORT` env var moved (API 8019) against a scratch `POSTGRES_DB`, `REDIS_URL=.../1` and `MLFLOW_TRACKING_URI=`.
- The FE has no ESLint config; use oxlint (`npm run lint`).
- Tests: `make test` (platform `BE/tests` + the pack's `tests/`, no services). Pack tests put the pack on `sys.path`
  (its `conftest.py`) for its `model_host`.
- The FE's DataTable owns the `dt-` CSS prefix; the driver-tree diagram uses `dtree-`.
- `register_prompts.py --update --promote` promotes EVERY template that differs from MLflow, not just the one you
  changed. To publish one prompt, add `--only <name> [<name> ...]`.
- A `usecase.yaml` change reaches users only after their session context is rebuilt: Admin → flush session
  contexts (or sign in again). Agents and MCP servers read the pack at start-up: restart the backend.
- The model contract id `ric-model/v1` is a protocol name stored in `app.models.protocol`; keep it.
- Gemini speech models only return WAV / PCM (`response_format: mp3` is a 400).
- Grok realtime (via the gateway) ignores `create_response: false` and replies after every utterance; the relay
  cancels untagged responses. It also ignores a `response.create` that adds no new conversation item, so each read
  is a `<read>` item + `response.create` with `metadata`. Keep the voice stateless (delete items) or it embellishes.
- Test voice mode from a script with a WebSocket client against :8019 (session cookie + `Origin: http://localhost:5173`,
  24 kHz PCM16 frames as `{type: audio}`, then `{type: speak, text}`); the browser audio path needs a real mic.
- Alerts: the scheduler is a separate process (`alerts`, :8107) started by `run_backend.py`; alert code changes need a
  backend restart. `make mail` starts Mailpit (opt-in compose profile `mail`) for alert emails; set the SMTP_* vars. The
  demo data is static (latest period = `binding.period.data.last`), so a rule fires once per window and then stays
  quiet; edit it (new version) or check a different window to see it fire again.
- Quick Look (`qlmanage`) hangs on PPTX slides with native charts; inspect decks with python-pptx instead.
