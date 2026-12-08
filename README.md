# Insights Copilot

A use-case-agnostic, persona-aware chat assistant platform. People ask questions in plain language about their part
of an organisation's **structured operational data** and its **knowledge documents** (standards, procedures,
policies), and get grounded, cited insights with conversation history.

**One platform, many clients.** The platform (`BE/`, `FE/`, prompt templates, app schema, eval runner) names no
industry, table or persona. Everything client-specific lives in a **use-case pack** under [usecases/](usecases/)
(tenant DDL + data, KPI catalog, knowledge documents, personas and users, driver trees, wording, theme, eval set),
chosen with `USECASE` in `.env`. A pack's `usecase.yaml` *binding* maps the platform's generic concepts (the scope unit
a user's access is made of, the time period, the knowledge base) onto the client's tables. Moving to a new client means
writing a new pack, not changing code: see [usecases/README.md](usecases/README.md).

The reference pack, [usecases/retail/](usecases/retail/), is a synthetic retailer; the examples in this README come
from it.

> **Status: Phase 1: working chat system.** React chat UI → FastAPI (SSE) → LangGraph Copilot
> orchestrator → A2A specialist agents → MCP servers → Postgres (row-level security, pgvector), with
> Redis for conversation context. See [Chat system](#chat-system). An **admin / governance** screen
> shows usage and an MLflow trace of every chat turn. See [Governance & agent observability](#governance--agent-observability).
> Users can **attach their own files** (PDF, PowerPoint, Word, Excel, CSV, Markdown, text) to a chat for ad-hoc
> analysis next to the governed data. See [Ad-hoc analysis over your files](#ad-hoc-analysis-over-your-files).
> **Verified queries:** agent SQL behind 👍 answers (or flagged by an admin) goes to a review queue; approved,
> parameterised queries are reused by the Data Analyst instead of writing new SQL. See [Verified queries](#verified-queries-known-good-sql).
> **Answer cache:** a chat's first question, asked again in the same data scope, is answered in under a second from an
> earlier answer while data, prompts and model are unchanged. See [Answer cache](#answer-cache).
> **What-if and forecasts:** "what will sales look like next month?", "what if we cut weekday labor hours by 10%?",
> "if out-of-stocks drop to 3%, what does conversion do?" are answered by predictive models hosted outside the copilot,
> registered by admins (endpoint, personas, on/off) and run by a Scenario Analyst agent. See
> [What-if simulation & forecasting](#what-if-simulation--forecasting).
> **Role guide and tour:** each role can see what it can ask (KPIs with live status, the data it can query with a
> row preview, the SOPs it can read, example questions per capability, what's out of bounds), and a guided tour shows
> new users around. See [Role guide, tour and use cases](#role-guide-tour-and-use-cases).
>
> **What's next:** driver-based simulation and saved scenarios, KPI driver-tree diagnostics, automated insights,
> alerts, dashboards, generated reports/decks, memory, a semantic layer, connectors and a cloud-agnostic
> (ports & adapters) architecture. Further out: fitting any client ecosystem (medallion lakehouses, KPI
> extraction from Power BI / Tableau, embedded BI) and an enterprise context engine for decision
> intelligence. See the [Vision & Roadmap](ROADMAP.md).

## Reference use case (the `retail` pack)
**Cascade Ridge Outfitters** is a fictional specialty outdoor retailer. The data covers the
**Puget Sound district (D10)**: 4 stores in FY2026 Q3 (2026-08-02 → 2026-10-31, NRF 4-5-4 weeks 27–39).

| Persona | User | Scope | KPIs |
|---|---|---|---|
| Store Manager | Daniel Okafor | S101 Seattle Downtown Flagship | Net Sales vs Plan · Conversion · ATV (+UPT) · Out-of-Stock Rate · Sales per Labor Hour |
| Store Manager | Priya Raman | S103 Tacoma Mall | (same) |
| District Manager | Laura Mitchell | All 4 stores | District Sales vs Plan · Gross Margin vs Plan · Shrink % · Labor Cost % · Turnover |

### Storylines embedded in the data
These give the assistant something real to find.

| Store | What happened | Where it shows up |
|---|---|---|
| **S101** Seattle Flagship | The Kestrel footwear vendor delay (wk 29–32) hit the flagship hardest because it was running lean. Then came unplanned price-match and service-recovery discounting on Footwear & Electronics (wk 33–36). | OOS spikes, conversion dip, sales below plan, then margin below plan and a high discount rate |
| **S102** Bellevue | Healthy store. Beats plan, strong camping and electronics, low shrink. | Benchmark / best practice |
| **S103** Tacoma Mall | Low conversion due to mall browsing traffic. Over-scheduled weekdays in wk 27–33, corrected from wk 34. Power outage on 2026-09-22. | SPLH and labor % red, then they recover |
| **S104** Everett | Newer store. High shrink on high-theft SKUs, high turnover (including a Department Lead), overtime from open positions, and an aggressive plan it misses. | Shrink 3.4%, turnover above 130%, sales vs plan about 94% |
| District | Labor Day camping sale, Fall Gear Up promo, camping clearance, October rain season (outerwear), atmospheric-river weekend 2026-10-24/25. | Seasonality, promo margin dilution, traffic dips |

## Repository Layout
```
.
├── ROADMAP.md                      # vision, what's shipped, and what's next
├── usecases/                       # use-case packs: everything client-specific (see usecases/README.md)
│   └── retail/                     # the reference pack
│       ├── usecase.yaml            # profile + binding (scope unit, period, knowledge, app-DB columns, tenant load,
│       │                           #   data guidance), web-app wording and theme, vocabulary, brand, leak_terms
│       ├── tenant/                 # 001 schema · 002 RLS policies (on tenant.allowed_scope())
│       ├── data/                   # silver-layer tables (CSV), one per tenant table
│       ├── data_dictionary.md      # ERD, grains, columns, reconciliation rules, RLS model
│       ├── knowledge/              # knowledge documents (SOPs here): markdown + front matter
│       ├── kpis/kpi_catalog.yaml   # governed KPI definitions with SQL + thresholds
│       ├── driver_trees/*.yaml     # KPI driver trees: how each KPI is diagnosed
│       ├── seed/                   # personas.yaml (tenant, personas, KPI pins, knowledge grants), models.yaml, demo.py
│       ├── security/               # user_access.csv (users → scope units), app_roles.csv
│       ├── model_host/             # reference model host (ric-model/v1); never imports the platform
│       ├── eval/                   # golden set + fixtures + eval_config.yaml (users) + judge_context.md
│       ├── scripts/                # data generator and validator
│       ├── tests/                  # the pack's tests (model host, driver-tree storylines)
│       └── docs/db/, .tbls/        # schema docs for this deployment
├── BE/                             # backend: the platform (uv project, Python 3.12)
│   ├── db/tenant/                  # 000 tenant schema + scope contract · 900 knowledge base (pgvector) + grants
│   ├── db/app/                     # app schema migrations (001-018)
│   ├── scripts/                    # loaders (load_tenant_data / load_app_data read the pack), run_backend.py, chat_cli.py
│   ├── tests/                      # platform tests, incl. a non-retail fixture pack and the use-case-agnostic guard
│   └── src/insights_copilot/
│       ├── usecase.py              # the use-case pack: profile, binding, words, UI config
│       ├── api/main.py             # FastAPI: sessions, history, SSE turns, feedback, audit, GET /api/usecase
│       ├── chat/                   # service (one turn), repository (Postgres), context_cache (Redis),
│       │                           #   answer_cache (reuse a first answer for the same question and scope)
│       ├── copilot/                # orchestrator (LangGraph) + A2A client
│       ├── agents/                 # A2A specialists: data_analyst, knowledge_advisor, document_analyst, viz_designer,
│       │                           #   report_builder, scenario_analyst, diagnostic_analyst (LangGraph + MCP)
│       ├── prompts/                # MLflow prompt registry client, generic templates, session context (Redis)
│       ├── mcp_servers/            # MCP: tenant_data (KPIs + guarded SQL), knowledge (hybrid search),
│       │                           #      user_docs (the chat's uploaded files: search, read, SQL over sheets),
│       │                           #      outputs (documents, decks, spreadsheets, infographics, images),
│       │                           #      models (registered predictive models: forecasts, what-ifs),
│       │                           #      diagnostics (walks the KPI driver trees for why-questions)
│       ├── diagnostics/            # driver trees: definition schema, the walk (attribution, segments, root
│       │                           #   causes), registry, admin API
│       ├── alerts/                 # alerts: rules (compile, window, schedule), engine (evaluate), notify (email,
│       │                           #   chat webhooks), service, scheduler process (worker.py), API
│       ├── predictive/             # model registry: protocol adapters (ric-model/v1, MLflow), contract checks,
│       │                           #   repository, admin API
│       ├── security/               # service auth + user scope (scope items), SQL guard
│       ├── admin/                  # governance API: usage dashboard, chat turns, turn + trace detail
│       ├── verified/               # verified queries: templates + parameters, candidates, review API, LLM draft
│       ├── uploads/                # user files: S3 storage, extraction, ingestion, DuckDB tables, REST API
│       ├── outputs/                # generated files: document model, checks, DOCX/PDF/PPTX/XLSX/CSV/PNG renderers, API
│       ├── observability.py        # MLflow tracing across API, A2A agents and MCP servers
│       └── rag/knowledge.py        # knowledge-document chunking + embedding
├── FE/                             # React 19 + Vite + TypeScript chat UI (names, words, theme from GET /api/usecase)
├── docs/model-contract.md          # how to serve a model the copilot can call (ric-model/v1)
├── eval/                           # regression runner (make eval), LLM judge, eval-set checks; the set is the pack's
├── infra/mlflow/                   # MLflow tracking server image (adds the Postgres driver)
├── scripts/                        # repo tooling: gen_db_docs.sh, erd/
└── docker-compose.yml              # Postgres 17 + pgvector, Redis 7, MLflow 3.18, RustFS (S3-compatible)
```

## Quick Start
Everything is wrapped in the root [Makefile](Makefile) (`make help` lists all targets):
```bash
make setup          # .env from .env.example (fill in secrets + LLM key; USECASE picks the pack), uv + npm dependencies
make infra db       # Postgres + Redis + MLflow, then load the pack's tenant data, knowledge embeddings, RLS, the app schema,
                    #   and register the agent prompts in MLflow (make prompts)
make up             # all backend services + UI  ->  http://localhost:5173   (Ctrl-C stops)
make set-password U=platform.admin   # seeded users (incl. the admin) need a password to sign in
make share          # public link for others to try it (Cloudflare tunnel, in tmux); make share-stop
make share-setup    # once, for a fixed link: SHARE_HOST=app.example.com in .env (a domain on Cloudflare)
make status         # containers, service ports, API health
make stop           # stop app processes        (make infra-down stops the containers)
make chat Q="Which stores need my attention?" USER_=laura.mitchell   # ask from the terminal (defaults: the pack's dev.user)
make test           # platform tests + the pack's tests (no services needed)
```
The same steps without make:
```bash
docker compose up -d --wait                    # Postgres (pgvector) :5433 + Redis :6380 + MLflow :5050 + S3 :9000
cp .env.example .env                           # fill in passwords + LLM_GATEWAY_API_KEY
cd BE && uv sync
uv run python scripts/load_tenant_data.py      # the pack's data + knowledge embeddings + RLS
uv run python scripts/load_app_data.py --demo  # app schema, users, KPIs, demo chats
uv run python scripts/register_prompts.py      # generic agent prompts -> MLflow Prompt Registry
uv run python scripts/run_backend.py           # MCP x3, A2A agents x4, API :8010 (one command)
cd ../FE && npm install && npm run dev         # UI at http://localhost:5173
```
Data generation (from `BE/`):
```bash
uv run python scripts/generate_data.py                         # regenerate data (deterministic)
uv run python scripts/validate_data.py                         # checks + full-quarter scorecard
uv run python scripts/validate_data.py 2026-08-23 2026-09-12   # scorecard for any date range
```

## Database (local Postgres)
One Postgres database, `retail_copilot`, with one schema per concern:

| Schema | Holds | Status |
|---|---|---|
| `tenant` | Client operational data: the 7 silver tables, with PKs, FKs, CHECK constraints and column comments | ✅ loaded |
| `app` | Application data: tenants, personas, users, store entitlements (RLS source), KPI semantic layer and mappings, chat history | ✅ loaded |

```bash
cp .env.example .env                          # set passwords
docker compose up -d --wait                   # pgvector/pgvector:pg17 on :5433, redis on :6380
cd BE
uv run python scripts/load_tenant_data.py     # (re)create tenant schema + SOP KB + RLS + verify
uv run python scripts/load_app_data.py --demo # migrate app schema + seed + demo chats + verify
docker exec -it ric-postgres psql -U copilot_admin -d retail_copilot   # explore: \dt+ tenant.*  \dt+ app.*
```
**Schema docs** live in the pack, [usecases/retail/docs/db/](usecases/retail/docs/db/), and are generated from the live database (`make docs-db`):
- **[usecases/retail/docs/db/index.html](usecases/retail/docs/db/index.html): interactive ERD explorer.** Both schemas in one
  self-contained, offline page. Pan and zoom, drag tables, click a table to highlight its
  relationships and see its columns, comments, indexes and constraints, focus on a table's
  neighbours, search across tables, columns and comments, and switch between all columns, keys only
  and names only. Deep links work, e.g. `index.html#app.users`.
  - In VS Code: run the task **DB: serve schema explorer**, then **Simple Browser: Show** with
    `http://127.0.0.1:8765`. You can also open the file in any browser.
- **[usecases/retail/docs/db/tenant](usecases/retail/docs/db/tenant/README.md) and [usecases/retail/docs/db/app](usecases/retail/docs/db/app/README.md):**
  Markdown reference pages with SVG diagrams, produced by [tbls](https://github.com/k1LoW/tbls).

Descriptions come from the `COMMENT ON` statements in the DDL. The app schema's soft references
into tenant tables are declared in [.tbls/app.yml](.tbls/app.yml) and drawn as dashed lines.
```bash
scripts/gen_db_docs.sh        # regenerate after a schema change (uses local tbls, else Docker)
scripts/gen_db_docs.sh diff   # exit non-zero if docs/db is out of date with the live DB
```

- **tenant** is disposable. The loader drops and reloads it: the platform's [BE/db/tenant/](BE/db/tenant/)
  (schema, scope contract, `kb_documents` / `kb_chunks` knowledge sections embedded with pgvector) around the pack's
  `tenant/*.sql` (tables and RLS policies) and CSVs.
- **app** ([BE/db/app/](BE/db/app/)) is durable. Migrations are applied once each (tracked in
  `app.schema_migrations`), and seeds are upserts that keep user customisations. Only
  `--reset --yes` drops it.
- The app schema has no hard foreign keys into tenant data (`store_id` and `employee_id` are
  soft references), so reloading tenant data never touches chat history.

### App schema
```
tenants ─< personas ─< persona_kpis >─ kpi_definitions ─< kpi_thresholds
   │           │                            │
   └─< users ─< user_personas ─< user_kpis ─┘
         ├─< user_roles         (feature access, e.g. platform_admin; independent of personas)
         ├─< user_data_access   (user → store_id; source of truth for RLS)
         ├── user_preferences   (custom instructions, response style)
         ├─< user_uploads ─< upload_chunks                    (the user's files; text chunks + embeddings)
         │        └──────────────┐
         └─< conversations ─< conversation_uploads          (files attached to a chat)
                   └──────────< messages ─< tool_calls        (audit: exact SQL + store scope)
                   │  (user_id, persona_id) → user_personas
                   └── current_leaf_message_id ─┘  └─< message_feedback (👍/👎)

tenants ─< verified_queries ─< verified_query_sources >─ messages   (👍 / admin flag: why it's a candidate)
                  └────────< verified_query_examples                 (example questions, embedded)
tenants ─< answer_cache >─ messages                                  (first questions + the answer to reuse)
tenants ─< models ─< model_personas >─ personas                      (predictive models hosted elsewhere: endpoint,
              └───< model_events                                       contract, who may use them, on/off, change log)
users ─< alert_rules >─ kpi_definitions                              (alerts: KPI, stores, condition, window, cadence,
             ├──< alert_events ─< alert_deliveries                     channels; what fired, why, email / chat sent)
             └──< alert_audit                                          (who created / edited / paused / deleted)
```
The chat model works like Claude and ChatGPT:
- **Messages form a tree.** `parent_message_id` links each message to the one before it. Editing a
  user message or regenerating a reply creates a *sibling*. `conversations.current_leaf_message_id`
  marks the branch on screen, and `app.get_thread(conversation_id)` returns that branch root-first,
  with `sibling_index/sibling_count` for the `< 2/3 >` arrows.
- **The root is the system message.** It anchors the tree and records the persona and data scope. The
  system prompt itself is rendered on every turn from the prompt registry (see
  [Prompts and use-case context](#prompts-and-use-case-context)), and each assistant message records the
  prompt versions that produced it (`metadata.prompts`).
- **Turn-taking is enforced:** user → assistant → user. A conversation can't run under a persona
  the user doesn't hold. A parent message must belong to the same conversation.
- **Content is a JSONB array of typed blocks:** `text`, `tool_use`, `tool_result`, `citation`. Text
  blocks feed a full-text index used for chat search.
- **Data access is audited.** `tool_calls` records the tool, the exact SQL and the store scope of
  every data access in a turn.

## Chat system

```
 FE (React)  ──REST + SSE──►  API :8010 (FastAPI)
                                │  ├─ Redis: last 5 messages per conversation, sliding 5h TTL
                                │  ├─ Postgres app.*: conversations, message tree, tool-call audit
                                │  └─ MLflow :5050: one trace per turn (every service below sends its spans)
                                ▼
                     Copilot orchestrator (LangGraph; the LLM decides which agents to use)
                        ├──A2A (SSE)──► Data Analyst :9101 ──MCP──► tenant-data :8101 ──RLS──► tenant.*
                        ├──A2A (SSE)──► Knowledge Adv. :9102 ──MCP──► knowledge :8102 ─► tenant.kb_chunks
                        ├──A2A (SSE)──► Document Analyst :9104 ─MCP─► user-docs :8103 ─► app.upload_chunks
                        │                 (only when the chat has files)            + DuckDB over Parquet (S3)
                        ├──A2A (SSE)──► Visualization Designer :9103 (writes + validates Vega-Lite specs)
                        ├──A2A (SSE)──► Report Builder :9105 ──MCP──► outputs :8104 ─► object store + app.generated_files
                        │                 (documents, decks, spreadsheets, infographics, images)
                        ├──A2A (SSE)──► Scenario Analyst :9106 ──MCP──► models :8105 ──HTTP──► model endpoints
                        │                 (only when the persona has an enabled model)  (hosted elsewhere; local
                        │                                                                reference host :8201)
                        ├──A2A (SSE)──► Diagnostic Analyst :9107 ──MCP──► diagnostics :8106 ──RLS──► tenant.*
                        │                 (why-questions; only when the persona has an enabled driver tree)
                        └──tools set_alert / edit_alert / change_alert ─► app.alert_rules (alerts in your words)
 alert scheduler :8107 ── checks due alerts (run_kpi, diagnose over MCP, as the owner) ─► email / chat webhooks
```

**Stop.** While an answer is being generated, the send button becomes **Stop** (or press Esc). The turn runs in the
background on the server (closing the browser doesn't stop it), so Stop is an explicit request,
`POST /api/conversations/{id}/stop`:
- The orchestrator is cancelled where it is: the streaming LLM call is closed, charts still being designed are
  dropped, and every specialist agent still working gets an A2A `tasks/cancel`. The agent stops and reports the tool
  calls it had already made.
- What the user saw is kept: the message is saved with status `cancelled`, with the text streamed so far, the
  sources and charts that had arrived (citations without a source are removed), and a "You stopped this answer"
  note. The next question sees it as an unfinished answer.
- What ran is recorded and charged: the tool-call audit includes every call made before the stop (data that was
  read stays audited), and the tokens already used are charged. The trace is tagged `stopped`, and the admin trace
  list shows the turn as "■ stopped".
- It works on any API worker. The worker running the turn cancels it directly; another worker sets a short-lived
  Redis flag that the turn checks twice a second. Once the answer is saved (title and suggestions may still be
  running) there is nothing left to stop, and the endpoint answers 409. `make chat` stops on Ctrl-C.

**Queue and steer.** While an answer is being written, the empty message box alternates between "press Esc to stop"
and "press Enter to queue". A question typed then is **queued** and sent automatically when the answer is done (or
stopped); each queued question can be removed, or used to **steer the answer** being written instead
(`POST /api/conversations/{id}/steer`). The orchestrator takes the note before its next step, so the answer follows
it ("only last week", "also give the SKU-days"); the note is shown above the answer ("You added: ...") and saved
with it. A note that arrives after the answer is written is sent as the next question instead.

**Answer presentation.** The answer's opening line is highlighted by outcome: blue by default, light red when what
it reports is red against its target, green when all of it is green (from the status of the cited results). Each
question shows the person's avatar, the same badge as in the sidebar. KPIs are named by name (internal KPI codes are
not shown), formulas are shown as expressions, and knowledge documents are referred to by their title: clicking a
reference, or "View full document" on a cited passage in Sources, opens the whole document in a panel on the right
with the cited section highlighted. A new chat (button or Cmd+Shift+O / Ctrl+Shift+O) puts the cursor in the box.

**No fixed workflow.** Every agent is the same small LangGraph loop (`agent ⇄ tools`). The LLM picks
the tools, the order and when to stop. The orchestrator's tools are the two A2A agents, discovered from
their Agent Cards (`/.well-known/agent-card.json`), plus `lookup_kpis`, which reads the user's governed KPI catalog
(definitions, formulas, target bands) straight from the app database, so "what KPIs am I measured on" and "how is X
calculated" are answered in one quick step without an agent. The specialists' tools are MCP tools:

| MCP server | Tools |
|---|---|
| `tenant-data` | `get_data_catalog`, `list_kpis`, `run_kpi` (governed SQL from `app.kpi_definitions`, per scope unit plus the roll-up across the user's data access, with status, the target bands behind it and the components the value is computed from; the range as dates or as periods by number), `run_kpi_by_period`, `run_sql` (agent-written SELECT), `search_verified_queries`, `run_verified_query` (approved known-good SQL, typed parameters) |
| `knowledge` | `list_documents`, `search_knowledge` (pgvector cosine + full-text, RRF fused), `get_section` |
| `user-docs` | `list_documents`, `search_documents` (hybrid, like SOPs), `read_document` (page / slide range), `query_tables` (DuckDB SQL over spreadsheet sheets) |
| `models` | `list_models` (the persona's enabled models and their inputs), `describe_model` (model card), `run_model` (inputs checked against the model's schema and the user's stores, then the endpoint is called) |

**Visuals (LLM-designed).** Every Data Analyst reply that returns 3 or more rows goes to the
Visualization Designer agent, which runs in parallel while the answer streams. Its LLM writes a full
**Vega-Lite v6** spec: it chooses the chart type, encodings, transforms, layers and target rules.
It then calls `submit_chart`, which validates the spec and returns any errors so the agent can fix them
and resubmit. The validator ([vizspec.py](BE/src/insights_copilot/agents/vizspec.py)) enforces:
- **Schema:** the Vega-Lite JSON schema, the same version the browser renders.
- **Grounding:** data by name only (`{"data": {"name": "D1"}}`). Inline `values` and `url` loading
  are rejected, so the model can't type numbers.
- **Fields:** every field must exist in the data.
- **Axes:** one y-axis, with no mixing of measures of very different scale (checked against the rows).
- **Position constants:** data-space constants (`datum`), not pixels.

The browser renders accepted specs with `vega-embed` and attaches the real rows of the cited sources.
It applies the app theme (a validated categorical palette, light and dark mode, thin marks, hairline
grids), so the agent decides *what* to show and the design system decides *how it looks*. Each chart
has Chart, Table and CSV views, plus PNG/SVG export.

**CSV export.** Every data source behind an answer (governed KPI or generated SQL) keeps its result rows.
"Download CSV" in the sources panel exports exactly the rows the answer used, and "Preview rows" shows
them inline.

**Personas and sessions.** People sign in with email and password (see
[Sign-in and daily credits](#sign-in-and-daily-credits)); their persona decides what they see. District and
store personas are visually distinct: district in indigo, store in green. In the sidebar, Pinned chats sit above Recent
(lazy-loaded). Each chat has a ⋮ menu with Pin/Unpin, Rename (inline) and Delete (with confirmation).

**Typing assistance.**
- **Ask next.** After each answer, 1-3 follow-up questions appear under the latest reply. A short LLM call
  generates them in parallel with the chat title, after the conversation is unlocked, so they never delay the
  next question. They're grounded in what the assistant can answer: the persona's stores and data period, its
  SOPs and the chat's files. Clicking one puts it in the message box to edit; nothing is sent automatically.
  They're saved on the message (`metadata.suggestions`) and streamed as a `suggestions` SSE event.
  `SUGGEST_MODEL_ID` can point at a smaller model.
- **Inline completion.** While typing, grey ghost text completes the message: press Tab or → to accept and Esc
  to dismiss. It runs in the browser with no model call per keystroke, using `GET /api/me/autocomplete`:
  - whole questions: persona starters, earlier suggestions and the user's own past questions;
  - domain terms, including multi-word ones ("out-of-st" → "ock Rate", "Tac" → "oma Mall"): KPIs, stores,
    categories, products, vendors, SOPs, the user's files and retail metrics.

**Voice mode.** The wave button next to the mic turns the chat into a spoken conversation, like voice mode in
consumer assistants. What the user says becomes their message in the chat, exactly as if typed; the copilot
answers in the chat as usual, with charts, sources and files, and the answer is read aloud as it streams,
sentence by sentence from the first one written. Users can talk over it to interrupt. The wave button turns voice
mode on and off; while it is on, a small floater above the button shows the state (listening, thinking,
speaking; tap it to stop the voice). Typed questions during voice mode are read aloud too.

```
 browser mic (PCM16 24 kHz) ──WS /api/voice/live──► API relay ──WS──► gateway /v1/realtime (VOICE_AGENT_MODEL)
                                                                     server VAD + transcription
   ◄── {transcript} ─────────────────────────────────┘
   the chat posts it as a normal turn (POST /turns, SSE): agents, charts, files, audit, credits
   each finished sentence of the streaming answer ──► {speak} ──► relay ──► "<read>…</read>" ──► voice audio ──►
```

- **Nothing is said that isn't in the chat.** The realtime model (default `grok-voice-3-0`, voice "Liora") is used
  only for its ears and its voice: it detects speech, transcribes it, and reads the chat's answer word for word
  (via `speakable()`, the same clean-up as read-aloud: no citation ids, tables become "the details are in the
  table on screen"). It starts a reply of its own after every utterance whatever the session settings say, so the
  relay cancels any reply it didn't ask for and drops its audio. Each part it reads is tagged, and the voice is
  kept stateless (heard utterances and finished reads are removed from its context) so it doesn't add words.
- **Interrupting.** Speech detected while it reads flushes the browser's playback and drops queued parts; if an
  answer is still being generated, it is stopped (like pressing Stop) and the new question is sent.
- **The key stays on the server.** The browser talks only to the API relay, authenticated by its session cookie
  (with an Origin check); the API connects to the gateway with its own key.
- **Prompt and voices.** The reading instructions are the generic registry template `voice_agent`, filled from
  the session context (`voice_guidance` in the use-case profile, for pronunciation). One voice: `VOICE_AGENT_VOICE`.
- **Limits and cost.** Calls end after `VOICE_AGENT_MAX_MINUTES` (15) or when the user's credit runs out.
  Connected time is charged at `VOICE_AGENT_USD_PER_MINUTE` (Grok Voice is billed per hour of audio, about $0.08 a
  minute); answers are charged as normal turns. Each call is recorded in `app.voice_sessions` (model, voice,
  duration, cost, what was heard and said, conversation).

**Voice: speech-to-text and text-to-speech.** Both go through the same LLM gateway; the models are set
in `.env` (`STT_MODEL_ID`, `TTS_MODEL_ID`, `TTS_VOICE`, `TTS_INSTRUCTIONS`).
- **Dictation (STT):** the mic button in the message box records in the browser, which encodes 16 kHz
  mono WAV itself, so the format is the same in every browser. `POST /api/voice/transcribe` sends it to
  `grok-stt-1-0`. The transcript goes into the box for review; nothing is sent automatically.
- **Read aloud (TTS):** the speaker button on an answer calls `POST /api/voice/speak {message_id, part}`,
  using `gemini-3.8-flash-lite-tts` with the "Leda" voice and a warm, business-friendly tone (`TTS_INSTRUCTIONS`).
  Gemini speech models return WAV; other models (e.g. `gpt-4o-mini-tts`) return MP3 (`TTS_FORMAT` overrides).
  - It only speaks the caller's own saved answers, never arbitrary text.
  - The server turns the answer into a speakable script: no citation ids or markdown, and tables are
    summarised as "on screen".
  - The script is split into sentence-aligned parts. The first part plays after about 3s while the
    next is fetched.

**Citations.** Every MCP result carries a citation: tables plus SQL for data, SOP id plus section for
policy. Each one gets an id (`[D1]`, `[S2]`) that the model cites inline. The UI renders the ids as
chips that open the sources panel (tables, generated SQL, SOP excerpts). Citations are collected from
tool results, never from the model's memory.

**Security, in layers.** The API authenticates the user from an HttpOnly session cookie (password sign-in;
swap `current_user` for SSO/OIDC). Each service hop
carries an internal bearer token, and the user id and persona travel as headers, never set by the LLM.
The MCP server resolves the user's stores from `app.user_data_access` itself. Agent SQL then goes through
four checks:
1. A sqlglot guard: one SELECT, only tenant tables, no `set_config` or `pg_*` functions.
2. The `copilot_agent_ro` role: SELECT-only and read-only, with a statement timeout.
3. A READ ONLY transaction with `SET LOCAL app.allowed_scope` (the user's scope unit ids; the pack's policies
   filter on them with `tenant.allowed_scope()`).
4. Postgres RLS on every store-scoped table. SOPs are also filtered by persona.

**Conversation continuity** ([BE/src/insights_copilot/chat/context_cache.py](BE/src/insights_copilot/chat/context_cache.py)):
- **Source of truth:** Postgres. Redis is a disposable hot window holding the last
  `CHAT_CONTEXT_MESSAGES=5` messages, written through after each message is saved.
- **Expiry:** a sliding TTL (`CHAT_CONTEXT_TTL_SECONDS=18000`, 5h) is refreshed on every read and
  write. On a miss (expired or evicted), the window is rebuilt from `app.get_thread`.
- **Coherence:** the cache records the leaf message it ends at. If a new message's parent differs
  (edit, regenerate, another device), the window is treated as stale and rehydrated.
- **Follow-ups from earlier results:** each answer in the window keeps its sources: data rows (capped) and SOP or
  file excerpts. The orchestrator lists them as citable ids in the `orchestrator_prior_data` prompt section.
  A question the earlier results already answer (the highest week, a difference, the total of two results, a
  threshold already quoted) is answered from them without new agent calls. `chart_earlier_data` charts earlier
  data without querying it again. Reused sources appear under the answer marked "earlier in this chat".
- **Concurrency:** a per-conversation Redis lock prevents two generations racing on one thread.
- **Debug view:** `GET /api/conversations/{id}/context` shows what the next turn will see.

**SSE events** (`POST /api/conversations/{id}/messages`): `turn.started` (includes the context
source), `agent.step` (delegations and nested MCP tool calls), `answer.delta`, `answer.reset`,
`file` (a file the Report Builder created), `alert` (an alert set or changed: its card), `answer.completed`, `conversation.title`, `error`, `done`. The turn runs as a background task, so a
disconnected browser doesn't lose the answer.

**Try it without the UI:**
```bash
cd BE
uv run python scripts/chat_cli.py "How did my store do against plan last quarter?"
uv run python scripts/chat_cli.py --user laura.mitchell "Which stores need my attention?"
uv run python scripts/chat_cli.py --conversation <id> "Why, and what does the SOP require?"
```

**Model.** `LLM_MODEL_ID` in `.env` is the default (via llmgateway.io). Each person can pick another one in
**Settings > Answers > Model**, out of the catalog [BE/config/chat_models.yaml](BE/config/chat_models.yaml) (id,
label, provider group, price), grouped by provider. Each answer shows the model that wrote it.
- The catalog is built from the gateway's model list by `cd BE && uv run python scripts/sync_chat_models.py --match
  '^gpt-' '^qwen' ... --write`: text chat models only, each checked for tool calling (the agents need it), with the
  gateway's labels and prices. It is read on every turn; edit it freely.
- The choice is saved on the person's account (`app.user_preferences.chat_model`, migration 017; NULL = the default)
  and answers the whole turn: the orchestrator and every specialist agent (the model travels in the A2A message
  metadata). Titles, suggestions and file summaries stay on their own models. API clients can also send `model` on a
  message (`GET /api/me/models` lists them); a model that isn't offered is a 422.
- Credits use the chosen model's price (the catalog's prices, overridden by `LLM_PRICING`). Cached answers are kept
  per model. `make eval ARGS="--model <id>"` compares models on the eval set.

## Sign-in and daily credits

**Home page.** A shared link opens on a public home page (`GET /api/about`, no sign-in): what the copilot is, how
it helps, how it works, what people can ask and who it's for, then Sign in / Create account. Its wording comes from
the use-case profile (`home:` in [data/usecase.yaml](data/usecase.yaml): headline, summary, benefits, one line per
capability), the Agent Cards (example questions) and the persona seed (roles); a profile without `home:` still gets a
working page. Signed-in people reach it from the role tiles with "About". A chat link (`#/c/...`) skips it.

**Accounts.** People sign in with email and password. The browser holds only an opaque HttpOnly cookie, and
the server stores its SHA-256 (`app.auth_sessions`, 7-day sliding expiry). Passwords are scrypt hashes
(`app.user_credentials`). Ten wrong passwords in a row lock the account for 15 minutes.
- **Self sign-up** needs the invite code in `SIGNUP_CODE` (empty = closed) and asks only for name, email
  and password.
- **Sign in with Google** (optional: `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`). OpenID Connect code flow with
  PKCE ([accounts/google.py](BE/src/insights_copilot/accounts/google.py)). A Google identity links to the
  account with the same verified email; a new person enters the invite code once, then continues with Google, and
  gets an account without a password (`app.user_identities`, migration 018). Offered on `http://localhost:5173` and
  `https://<SHARE_HOST>`; each needs `<origin>/api/auth/google/callback` among the OAuth client's redirect URIs.
- **Roles to try.** After signing in, people pick a tile: one per seeded persona user (Daniel, Store
  Manager S101; Priya, Store Manager S103; Laura, District Manager D10). They can switch at any time.
  - Picking a role the first time creates that person's **workspace** for it: an `app.users` row named
    `<account>~<profile>` with a copy of the profile's persona, data access and KPIs.
  - Chats, files, row-level security and the audit all key on the workspace, so each person's chats stay
    private. Every turn records who (the account) used which role (Usage tab: "Jane Doe ·
    jane.doe~daniel.okafor · Store Manager"; the user filter includes an account's workspaces).
  - Credits are per person, shared across all their workspaces.
  - Admins can try roles too, with "Try the copilot" on the admin screen and "Admin" in the sidebar to go
    back. Admins aren't metered.
- **Admins** add accounts, reset passwords and change a person's allowance on the Users tab, which also
  lists the roles each person has tried.
- **Seeded users** (demo personas, `platform.admin`) have no password until you set one:
  `make set-password U=<username>`.
- **Local scripts** (`make chat`, the eval runner) sign in through the database with an unmetered session,
  so they never use or hit anyone's credits. This only works where the app's database is reachable.

**Daily credits.** Every LLM call made for a user is priced and charged to `app.usage_ledger`: the chat turn
(the orchestrator and all agents), the follow-up suggestions and the chat title. Generated images are charged at the
cost the gateway reports for each image (`IMAGE_PRICE_USD` when it reports none).
- Price = tokens × `LLM_PRICING` (USD per 1M input/output tokens, per model). Credits = cost /
  `USD_PER_CREDIT`.
- The default is `CREDITS_PER_DAY=5` at $0.05 each, so **$0.25 a day**. On `gpt-4.1-mini` a typical question
  costs about $0.008–0.01, so that's roughly 25–30 questions.
- The day is the user's own (their time zone is taken at sign-up), and the allowance refills at their
  midnight.
- A question only starts when credit is left. A started answer always finishes, so the last one of the day
  can take the balance slightly below zero. After that, chat and voice are refused (HTTP 402) until midnight.
- Voice isn't priced, but it stops with the credits. Embeddings for search aren't priced either (fractions
  of a cent). Platform admins aren't metered.
- The sidebar shows what's left and when it refills, updated after every answer (`credits` SSE event,
  `GET /api/me/credits`).

## Role guide, tour and use cases

Made for people trying the copilot for the first time (peers, analysts giving feedback), and generic: every word
comes from the use-case profile, the persona seed, the Agent Cards and the registries, not from the UI code.

- **Use case** (role tiles page): a picker of the use cases the deployment serves (`GET /api/usecases`; today the one
  profile loaded from `USECASE_FILE`, named by its `usecase: {key, label}` block), with the organisation and data
  period. The page lists more as more profiles are served.
- **About your role** (the ⓘ button in the sidebar; `GET /api/me/guide`): tabs for
  - *Overview*: the role, its data access, data period, topics, review rhythm, starter questions, tips, and what is
    outside what it can ask;
  - *What you can ask*: one card per capability the role is offered (the same rule as the orchestrator: forecasts only
    with a granted model, why-questions only with a granted driver tree), with the granted models and trees, and
    example questions. Clicking one opens a new chat with it in the composer;
  - *KPIs*: definition, formula, target bands per store and the current value with its status;
  - *Data*: the tables the copilot queries, their columns, and a preview of the rows the person may see
    (`GET /api/me/guide/data/{table}`, through the tenant-data MCP server, so row-level security applies);
  - *SOPs*: the documents the role can read, opened in full (`GET /api/me/guide/sops/{id}`, through the SOP MCP server,
    so the documents' readable-by lists apply).
- **Guide** (bottom of the sidebar, roles only, not the admin screens): a guided tour that spotlights the composer,
  suggestions, KPI cards, attachments, voice, what an answer contains, the role guide, chats, files, settings and
  switching roles. Steps only appear for what is on screen and offered to the role. It never starts by itself: on
  a person's first 3 role entries (any role, counted per account so it follows them across browsers; a refresh is not
  a new entry) the button pulses and a bubble offers it, and once they take the tour it isn't offered again
  (`TOUR_PROMPTS`, `POST /api/auth/tour`, migration 019). The Guide button always starts it.

Example questions and tips per persona live in the profile (`guide.personas.<persona>.examples.<agent key>` and
`tips`); a capability without examples there shows its Agent Card's skill examples. `tests/test_guide.py` checks the
profile's guide block against the capabilities the code knows.

## Settings and personalisation

The ⚙ button in the sidebar opens **Settings**. Changes apply at once and save automatically.

| Section | Setting | Where it acts |
|---|---|---|
| Appearance | Theme (system / light / dark), density (comfortable / compact), font (Inter / system / serif), text size of the conversation | The browser (`data-*` attributes on `<html>`, read by `index.css`; charts and the driver-tree diagram follow the theme). Kept in localStorage too, so the theme is right before the first request |
| Answers | Model (the AI model that answers, from the chat-model catalog), answer length (concise / balanced / detailed), numbers (12,345 or 12.3k), default focus (one item of the user's data scope, when it has several), custom instructions (up to 1,500 characters), show the queries | The orchestrator prompt as `{{user_preferences}}` (from the session context). The default focus is applied in code: a question that names no part of the user's scope (no id, name or attribute of its items) and none of `scope_wide_terms` (use-case profile) is passed to the model with a note that it is about the default focus; the saved message is unchanged and the trace shows the note. Labels use the profile's `scope_unit`, so nothing is specific to a use case. "Show the queries" opens the SQL in Sources |
| Voice | Dictation language, read-aloud voice (`TTS_VOICES`), reading speed, read answers aloud automatically, live-voice voice (`VOICE_AGENT_VOICES`) | `/api/voice/transcribe` and `/api/voice/speak` read the user's choice; the speed is the browser's playback rate; the live voice call uses the chosen voice |
| Notifications | Alert emails on/off, a chat channel's incoming webhook (Slack, Teams, Google Chat; shown masked), quiet hours, a test message per channel | Alert delivery (see [Alerts](#alerts)): email to the account's address, posts to the webhook (https hosts on `ALERT_WEBHOOK_HOSTS` only); email and chat alerts that fire in quiet hours are held until they end |
| Start-up | Open this profile (accounts that work in several profiles) | After sign-in the app opens that profile instead of the role tiles (once per page load; Switch role still shows them) |

- **Whose settings:** a person's settings live on their account, so they follow them into every profile they use;
  the default focus is per role (workspace), because each role has its own data scope. Table `app.user_preferences`
  (migration 016), code in [accounts/preferences.py](BE/src/insights_copilot/accounts/preferences.py),
  API `GET` / `PUT /api/me/settings` (voices, default focus and profile are checked against what the user may pick).
- **Safe by construction:** settings change how answers are written, never what data a user can see or how sources
  are cited; custom instructions are framed that way in the prompt. Saving drops the person's session contexts, so
  the next question uses the new settings.
- **Answer cache:** settings that change an answer's text (answer length, numbers, default focus, custom
  instructions) are part of the cache key; users on the defaults share one cache, and appearance or voice settings
  never split it.

## Prompts and use-case context

The agent prompts are **generic**. Nothing about a client, an industry or a persona is written into them.
They live in the **MLflow Prompt Registry** as versioned templates with `{{variables}}`. Everything specific
to the use case and the user arrives as variable values. To point the copilot at a new use case, write a new
profile and personas. The prompts stay as they are.

```
 MLflow Prompt Registry                 Use-case profile               Postgres app.*
 copilot.orchestrator@production        usecases/<name>/usecase.yaml              personas: name, description,
 copilot.data_analyst@production        org, calendar, data topics,      guidance, knowledge sources
 copilot.knowledge_advisor ...                sanity ranges, root-cause      user: name, data scope, KPIs
   (edit + version in the MLflow UI)    method, chart conventions,     KPI catalog
        │                               agent cards                          │
        │                                      └──────────┬─────────────────┘
        │                         sign-in: POST /api/session builds the session context
        │                                                 ▼
        │                         Redis  session:{user}:{persona}:context  (JSON, 8h TTL)
        │                                                 │ read on every turn (rebuilt if expired)
        ▼                                                 ▼
   template  ──────────────── render ◄─────── prompt variables ──► sent to each A2A agent as `prompt_vars`
```

| Prompt (`copilot.` …) | Used by | Use-case / persona variables it reads |
|---|---|---|
| `orchestrator` | Copilot (every turn) | `assistant_name`, `organization_*`, `persona_*`, `data_scope`, `kpi_list`, `knowledge_*`, `calendar_notes`, `data_topics`, `routing_guidance`, `answer_guidance` |
| `orchestrator_files` / `orchestrator_wrap_up` | Copilot (files attached / step limit) | `file_list` / `findings` |
| `data_analyst` | Data Analyst | `kpi_catalog`, `domain_notes`, `sanity_checks`, `root_cause_method`, `readability_rules`, `calendar_notes`, `preloaded_context` (schema) |
| `knowledge_advisor` | Knowledge Advisor (the pack names it, e.g. "SOP Advisor") | `knowledge_name`, `knowledge_reference_example`, `domain_notes` |
| `document_analyst` | Document Analyst | `domain_notes`, `preloaded_context` (the chat's files) |
| `viz_designer` | Visualization Designer | `chart_guidance`, `sources` |
| `follow_ups` / `chat_title` | Ask-next suggestions / chat titles | `persona_name`, `scope_level`, `data_topics`, `out_of_scope_topics`, `files_note` |

Where each variable comes from:
- **Use-case profile** (the pack's `usecase.yaml`, e.g. [usecases/retail/usecase.yaml](usecases/retail/usecase.yaml)). `context` values go to
  every prompt and `agents.<key>` values go to one agent. `agents.<key>.card` is that agent's A2A card,
  which the orchestrator also reads as the tool description. The file also holds the composer vocabulary.
- **Persona** (`app.personas`, seeded from `personas.yaml`): `persona_name`, `persona_description`,
  `persona_guidance`, `scope_level`, `review_cadence`, `knowledge_list`, plus starter questions.
- **User**: `user_display_name`, `data_scope` (formatted by `scope_labels` in the profile), `kpi_list`.
  The tenant supplies `organization_name` and the KPI catalog supplies `kpi_catalog`.
- **Per call**: `today`, `agent_name`, `preloaded_context`, `sources`, `file_list`, `files_note`.

**Editing a prompt (business users).** Open the MLflow UI → *Prompts* (`make mlflow`, then Prompts).
Change the template, save it as a new version, then move the `production` alias to that version. Every
service picks it up within `PROMPT_CACHE_SECONDS` (default 60s), with no deploy or restart. To roll back,
move the alias back. With `PROMPT_ALIAS=latest` every saved version is served straight away (useful in
development). `GET /api/admin/prompts` lists the version each prompt is served at.

**Governance.** Each turn's MLflow trace is linked to the exact prompt versions every agent used
(`mlflow.linkedPrompts`), and so is the assistant message (`metadata.prompts`). You can filter feedback and
evaluations by prompt version.

**Resilience.** The repo ships the same generic templates
([prompts/templates/](BE/src/insights_copilot/prompts/templates)). They are served if MLflow is
unreachable or a prompt has not been registered yet, so chat keeps working. The span shows `source: bundled`
when this happens. A placeholder with no value renders as empty text and is logged once.

**Registering.** `make prompts` registers any prompt that is missing and sets `@production`. It never
overwrites a version edited in the UI. `make prompts-update` adds the repo's text as a new version wherever it
differs, without moving the alias.

**Session context.** The frontend calls `POST /api/session` at sign-in and `DELETE /api/session` at
sign-out. `GET /api/session/context` shows the variables the next turn will use. After editing personas or
the profile, `POST /api/admin/session-contexts/flush` (admin) makes every user's context rebuild on their
next turn. Profile edits also need a service restart.

## Ad-hoc analysis over your files

Users attach their own files to a chat and ask about them alongside the governed data and SOPs:
"which vendor in this scorecard had the worst fill rate, and did it show up in my sales?"

```
 Composer (📎 / drag & drop / paste)
   └─ POST /api/uploads ─► object store (S3 API): original file           status: processing
                         └► background ingestion (API process):
                              PDF pages · PPTX slides (text, tables, chart data, notes) · DOCX sections · MD/TXT
                              Excel / CSV sheets ─► header-row detection + type inference ─► Parquet ─► object store
                              chunk ─► embed ─► app.upload_chunks (pgvector + full-text) ─► 1-2 line summary
                                                                                    status: ready | failed
 Send message {content, attachment_ids} ─► app.conversation_uploads (file now belongs to the chat)
   └─ Copilot sees "Files the user attached" ─► ask_document_analyst (A2A) ─► user-docs MCP
```

- **Session-scoped.** A file is attached with a message and stays available to every later turn of that
  chat (header: "📎 2 files"). The Document Analyst tool is only offered to the orchestrator when the chat has
  files. It can be combined with the Data Analyst, e.g. compare a vendor spreadsheet with store sales.
- **Spreadsheets are data, not text.** Each sheet becomes a Parquet table. The agent answers with DuckDB SQL,
  so totals and rankings are computed, not read off the rows. Results come back as data cards, charts
  (Visualization Designer) and CSV export, exactly like tenant data. Text documents use hybrid search
  (pgvector + full-text, RRF) plus page-range reads.
- **Citations `[U#]`.** File passages cite the file and page / slide / section. Spreadsheet results cite the
  DuckDB SQL and the file.
- **Library.** The folder icon next to Help (bottom left) opens "Your files": every upload grouped by day with
  its upload time, size, pages / sheets, status, summary and the chats that use it. From there a file can be
  used in the current chat, downloaded or deleted.
- **Isolation and safety.**
  - Uploads are visible only to their owner (REST API), and only inside the chats they're attached to (MCP).
    The user and conversation come from trusted headers, never from the LLM.
  - File types are checked by extension and content (magic bytes). The size limit is `UPLOAD_MAX_MB` (25) and a
    chat holds at most `UPLOADS_PER_CONVERSATION` (10) files.
  - LLM-written DuckDB SQL passes a sqlglot guard (one SELECT, only the chat's tables, no table or file
    functions). It runs in a fresh in-memory DuckDB with external access disabled and configuration locked,
    plus memory, row and time limits.
  - Deleting a file purges its objects and extracted text. The row stays, so old messages still show the
    attachment.
- **Object store.** Any S3-compatible store, set with `S3_*` in `.env`. Locally it is
  [RustFS](https://github.com/rustfs/rustfs) on `127.0.0.1:9000` (console `:9001`, `make storage`), because MinIO no
  longer publishes community images. MinIO or AWS S3 work unchanged. The API creates the bucket on startup and
  resumes ingestion that was interrupted by a restart.
- **Not supported (yet):** scanned PDFs (no OCR), legacy `.ppt` / `.doc` (save as `.pptx` / `.docx`), images.

## Generated outputs: documents, decks, spreadsheets, images

Users turn a conversation into something they can send or present: "make a 5-slide deck of this for my weekly
review", "export that table to Excel", "write this chat up as a PDF for my manager", "an infographic of Q3 for the
team board". Files appear under the answer as download cards (images and infographics preview inline) and in the
file library's **Created** tab.

```
 orchestrator ──create_output (one call per file, in parallel)──► Report Builder :9105 (A2A)
   │  stages this turn's sources + charts in Redis                   │ get_material  (preloaded)
   │                                                                 │ read_skill    (deck | document | spreadsheet |
   │                                                                 │                infographic | image, on demand)
   │                                                                 │ create_document / create_deck / export_data /
   │                                                                 │ create_infographic / generate_image
   │                                                                 ▼
   │                                           outputs MCP server :8104
   │                                             material = this user's conversation (app.messages) + staged turn
   │                                             check the document model ─► render ─► object store + app.generated_files
   ◄── `file` SSE events + `file` content blocks ────────────────────┘
```

- **A document model, not file bytes.** The Report Builder's LLM writes one format-neutral model
  ([outputs/model.py](BE/src/insights_copilot/outputs/model.py)): sections or slides of blocks (heading,
  paragraph, bullets, KPI tiles, table, chart, image, callout). Renderers turn it into files deterministically:
  **DOCX** (python-docx), **PDF** (reportlab), **Markdown**, **PPTX** (python-pptx), **XLSX** (xlsxwriter) and **CSV**,
  and **PNG** infographics (SVG rasterised by vl-convert). The same model can become a DOCX and a PDF.
- **Grounded like an answer.** Tables and charts reference a source by id and the renderer attaches the real rows.
  A chart reuses the conversation's Vega-Lite spec (`chart_id`), or is a simple new chart over a source, which
  becomes a **native, editable chart** in PowerPoint and Excel. Numbers written in prose, KPI tiles and takeaways
  must be numbers the user has already seen (data cells or numbers in the answers; rounding and % forms are
  accepted). Anything else is sent back to the model to fix. After two attempts the file is made and the unmatched
  figures are flagged on its card. Documents end with a Sources list; every slide names its sources in the footer.
- **Scoped to the user.** The outputs server reads the material itself, from the trusted user and conversation
  headers: that user's saved messages plus this turn's sources (staged in Redis by the orchestrator because they
  aren't saved yet). A file can only contain data the user was shown under their own access. Downloads are
  owner-only (`GET /api/outputs/{id}/content`).
- **Skills.** Format know-how (deck storyline, document structure, exports, infographics, image prompts) lives in
  five generic registry prompts (`skill_deck`, `skill_document`, ...). The agent sees a one-line index and reads a
  skill only when it makes that format, so its prompt stays small and each skill can be tuned in MLflow.
- **Images.** `generate_image` uses the gateway's OpenAI-compatible `/images/generations` (`IMAGE_MODEL_ID`, default
  `z-image-turbo`; empty turns images off), at most `IMAGES_PER_TURN` per request. Generated images illustrate; they
  never carry data (charts, numbers and infographics are drawn from the data). They are labelled AI-generated.
- **Brand.** Colours, font, logo and optional PowerPoint / Word templates come from `outputs.brand` in
  the pack's `usecase.yaml`, so a client's look applies without code changes.
- **Recorded.** `app.generated_files` keeps each file's owner, chat, message, format, sources, and the document
  model it was rendered from. The tool calls are in the turn's audit and MLflow trace.

## What-if simulation & forecasting

"What will my sales look like over the next 4 weeks?", "What if we cut weekday labor hours by 10%?", "If out-of-stocks
drop to 3%, what does conversion do, and which store gains most?" are answered by **predictive models that are hosted
outside the copilot** and registered by admins. The copilot never loads model files: a model is an HTTP endpoint that
speaks a registered API contract.

```
 admin (Models tab) ──► app.models registry: endpoint, contract (input JSON Schema), personas, enabled, health
                                │ read on every call: changes apply to the next question
 orchestrator ──ask_scenario_analyst (offered only if the persona has an enabled model)──► Scenario Analyst :9106
                                                         │ list_models (preloaded: this persona's models + inputs)
                                                         │ run_model(model_key, inputs, purpose)   one run per scenario
                                                         ▼
                                       models MCP server :8105
                                         registry check ─► inputs vs schema ─► data scope (user's stores only)
                                         ─► protocol adapter ──HTTP──► model endpoint (ric-model/v1 | MLflow serving)
   ◄── estimate table + summary + assumptions + warnings, cited as [M1] ──┘
```

- **Models are endpoints, not files.** An admin registers a URL. A `ric-model/v1` endpoint describes itself (name,
  kind, version, input JSON Schema, model card with training data, fit metrics and limitations), answers `/health` and
  runs `/predict`. MLflow / Databricks serving endpoints (`/invocations`) work too, with the inputs entered by hand.
  The contract is in [docs/model-contract.md](docs/model-contract.md); other platforms are one adapter in
  [predictive/clients.py](BE/src/insights_copilot/predictive/clients.py).
- **Admins decide who gets what.** The **Models** tab lists every model with its endpoint, personas, health, runs and
  👍/👎. Admins register a model (paste a model's URL or a host's `/models` catalog, pick, grant personas), edit its
  description and examples (the agent reads them to choose a model), grant or revoke personas (none = nobody), switch
  it on or off (on needs a passing health check), re-read its contract, and test-run it under any stores. Every change
  is in the model's change log, and a version change reported by the endpoint is logged too.
- **Safe by construction.** The models MCP server re-reads the registry on every call, so a disabled or revoked model
  is unavailable on the next question. Inputs are validated against the registered schema before anything is sent.
  The model's data-scope input (`store_ids`) is filled with the user's stores, and stores outside their access are
  refused. Only the inputs leave the copilot, never the user's identity or conversation. Tokens come from `MODEL_*`
  environment variables named in the registry; the token itself is never stored.
- **Estimates look like estimates.** Results are `[M#]` sources (teal), separate from data `[D#]`. Data cards carry an
  **Estimate** badge. The Sources panel shows the model and version, the inputs it ran with, its warnings (always
  shown) and assumptions. The table goes into charts, decks and spreadsheets like any data. Forecasts chart as actuals
  plus a dashed forecast with its interval band. The orchestrator says "the model estimates", gives the range, and
  says so when no approved model covers a question instead of projecting numbers itself.
- **Audited.** Each run is a `run_model` row in `app.tool_calls` (inputs, duration, errors) and an `mcp.run_model`
  span in the turn's MLflow trace (endpoint, version, request id); `app.v_model_usage` rolls them up per model.

**The three models today** (served by the retail pack's reference host [usecases/retail/model_host](usecases/retail/model_host), fitted from the data when
it starts; `make up` starts it on :8201, and `db/app/seed/models.yaml` registers them for both personas):

| Model | Kind | Method | Answers |
|---|---|---|---|
| Weekly sales forecast | forecast | Damped-trend exponential smoothing per store, 80% prediction intervals; backtest error reported next to a naive recent-average forecast | "What will sales be over the next 4 weeks?" (1-13 weeks ahead, by store or combined) |
| Labor hours what-if | simulation | Labor cost and productivity from the change in hours; conversion through a staffing-coverage elasticity fitted on daily data (store + weekday effects). In this data the elasticity is not significant and the model says so; it warns when a scenario leaves the observed staffing range | "What if we cut weekday labor hours by 10%?" |
| In-stock what-if | simulation | Conversion vs out-of-stock rate, within-store regression on weekly data (about −0.2 conversion points per point of out-of-stock rate); a category's change moves the overall rate by its share of SKU-weeks | "If out-of-stocks drop to 3%, what does conversion do?", "What is fixing footwear stock-outs worth?" |

## Diagnosis with KPI driver trees

"Why were my sales down in weeks 29 to 32?", "Why is S103's labor cost so high?", "What drove the margin drop at S101?"
are answered by walking a **driver tree**: the organisation's agreed way to diagnose a KPI, written down once. A tree
captures what an experienced manager does in their head: how the KPI breaks down, which levers move each driver,
where to slice the data, when a move is big enough to matter, and what to check next. The walk itself is
deterministic, so the same question gets the same diagnosis every time; the agent chooses the tree, period and
baseline, asks for more evidence where the walk points, and explains the result.

```
 admin (Driver trees tab) ──► app.driver_trees registry: definition (YAML), version, personas, enabled
                                 ▲ seeded from the pack's driver_trees/*.yaml          │ read on every call
 orchestrator ──ask_diagnostic_analyst (offered only if the persona has an enabled tree)──► Diagnostic Analyst :9107
                                                  │ list_driver_trees (preloaded: the trees, their nodes, guidance)
                                                  │ diagnose(tree, focus weeks, baseline, stores, start node)
                                                  │ drill_driver / driver_trend (more evidence, at most two calls)
                                                  ▼
                                diagnostics MCP server :8106 ── engine (diagnostics/engine.py)
                                  one grouped query per source and dimension ─► SQL guard ─► read-only, under RLS
   ◄── walk: root causes with their path, share of the change, hotspot, confidence; cited [D#], drawn as a tree ──┘
```

**What a tree holds** ([usecases/retail/driver_trees](usecases/retail/driver_trees), schema in
[diagnostics/tree.py](BE/src/insights_copilot/diagnostics/tree.py)):
- **Sources**: a `FROM` clause, the week and store columns, and the dimensions to slice by (category, vendor,
  product, weekday/weekend, store, promotion, ...).
- **Nodes**: a governed measure (`sum`, or `num / den` as a ratio of sums), unit, direction, KPI code, materiality
  threshold, the persona's **guidance** ("conversion down with traffic steady means in-stock or coverage") and SOP
  references.
- **How a node breaks down**: identity children (`multiplicative`, e.g. net sales = traffic x conversion x ATV;
  `additive`; or `mix_rate`, a ratio split by one dimension into a mix effect and a rate effect) and **influence
  drivers**, levers with an expected effect (out-of-stock rate pushes conversion down) but no identity.
- **Policy**: when to follow a branch (share of the parent's change, default 25%), how many branches, how deep, and
  what share makes a segment a hotspot (50%).

**How the walk works** ([diagnostics/engine.py](BE/src/insights_copilot/diagnostics/engine.py)):
- **Baselines**: the previous weeks of equal length, the rest of the data, explicit weeks, or peer stores over the
  same weeks. Sums are scaled to the focus period's size so different lengths compare fairly. Every diagnosis also
  reports the KPI against the other baselines and the plan, so "down vs plan but flat vs last month" is visible.
- **Attribution**: multiplicative children by LMDI (log-mean Divisia; contributions add up to the change exactly),
  additive by their deltas, ratio KPIs by mix and rate (`Σ (w1 − w0)(r0 − R0) + Σ w1 (r1 − r0)`, exact).
  Influence drivers count when they moved materially in the direction that explains the node; their week-by-week
  correlation with the node is reported as supporting evidence.
- **Where the move sits**: each walked node is broken down by its dimensions; the dimension where one segment
  explains the most of the movement leads (explanatory power and succinctness, as in Adtributor), a segment with
  50%+ is a hotspot, and the hotspot is drilled once more by the other dimensions (Footwear → Kestrel Brands).
- **Root causes**: the deepest drivers on each followed path, with their path, share of the top-level change and a
  confidence grade (high: an arithmetic link carrying a large share; medium/low: influence links graded by
  concentration and co-movement). Drivers that moved against the change (e.g. traffic up while conversion fell) are
  reported as **offsetting**, and their own causes too.

**What the user sees**: the answer, and under it the walked tree (React Flow, top-down: the KPI at the top, its
drivers below): the path in red, offsetting branches in amber, influence links dashed, the root causes as chips, the
comparisons with other baselines and plan, and a detail panel per node (numbers, guidance, the segment breakdown,
SOP references). In the chat the nodes stay readable (never under 85%; a wide tree is dragged sideways); full screen
fits the whole tree with wheel zoom; the download menu saves the whole tree as PNG or SVG, like the chart cards.
"Whole tree" shows the branches the walk didn't need. Evidence tables are separate sources that the Visualization Designer can chart.

**Admins** (Driver trees tab): each tree as a blueprint diagram, persona grants, on/off, usage and 👍/👎, a test
run on any stores and weeks, and the YAML definition, validated against the schema, the SQL guard and a dry run of
every query before it is saved as a new version. Seeded trees follow their file on `make db-app` until an admin
edits them; after that the edit is kept.

**The trees today** (seeded for the personas named in each file):

| Tree | KPIs | Breaks down into | Finds in the demo data |
|---|---|---|---|
| Net sales | SM_01, DM_01, SM_02-04 | traffic x conversion x ATV; ATV = UPT x net price per unit; conversion ~ out-of-stock rate, floor coverage; price ~ discount rate, return rate, list-price mix | S101 weeks 29-32: conversion −1.1 pts (86% of the drop) ← out-of-stocks +5.8 pts, 98% at Kestrel Brands |
| Gross margin | DM_02 | category mix + margin rate within categories; rate ~ discount rate, return rate, initial markup | S101 weeks 33-36: discounting outside any promotion, mostly Footwear, plus returns; weeks 37-38: promotion depth, in line with plan |
| Labor cost and productivity | DM_04, SM_05 | cost per hour ÷ sales per labor hour; SPLH = net sales ÷ hours; hours ~ hours vs budget, hours vs schedule | S103 weeks 27-33: hours +15% (82% on weekdays) ← schedule 117% of the labor budget |
| Shrink | DM_03 | category mix + loss rate within categories, by theft-risk tier, product, store | S104 vs peers: loss rate within categories, high-theft items 3-4x the other stores |

**Try it** (store manager `daniel.okafor`, district manager `laura.mitchell`):
- "Why were my sales down in weeks 29 to 32?" · "Why did my conversion drop in September?" · "What drove the sales
  miss in week 31?" · "Why was my sales per labor hour low in weeks 27 to 33?"
- "Why was S101's gross margin down in weeks 33 to 36, and what should I do about it?" · "Why did district margin drop
  in weeks 37 and 38?" · "Why is S103's labor cost so high in weeks 27 to 33?" · "Why is S104 selling so much less
  than the other stores?" · "Why is shrink so high at S104?"

## Alerts

"Tell me when shrink at S104 goes above 3%", "weekly, let me know if any of my stores is RED on sales vs plan", "alert
me if conversion drops 10% week over week": people set alerts **in their own words in chat**, and each one is compiled
into a **governed rule** on a governed KPI, never improvised SQL. The rule is checked on a schedule under the owner's
row-level security; when it is met, the person is told in the app, by email or in their chat channel, with **why it
fired** (the KPI's driver tree), and one click opens a chat that explains it.

```
 chat: "tell me when ..." ──► orchestrator tool set_alert (args = the rule; edit_alert / change_alert change one)
                          ──► compile_rule: KPI in the governed catalog, units within the owner's access, condition
                              complete ──► app.alert_rules ──► first check now
 alert scheduler :8107 (its own process; every ALERTS_TICK_SECONDS, claims due rules with SKIP LOCKED)
   check ─► owner's scope now ─► window: latest complete fiscal week(s) ─► run_kpi (tenant-data MCP, under RLS)
         ─► met? ─► app.alert_events (once per rule version, window and breaching stores)
                  ├─► diagnose (diagnostics MCP: the KPI's driver tree over the window; no LLM) ─► "Why: ..."
                  └─► app.alert_deliveries: email (SMTP) · chat channel (Slack / Teams / Google Chat webhook)
                        held during the person's quiet hours, retried 3 times
 FE: 🔔 bell (unread count) ─► Alerts panel: notifications ("Why did this happen?" ─► a chat with the why-question,
                                linked to the notification) and the person's alert rules (pause, check now, edit, delete)
```

**What a rule is** ([alerts/rules.py](BE/src/insights_copilot/alerts/rules.py), table `app.alert_rules`, migration 020):
- **KPI**: a code from the governed catalog (`app.kpi_definitions`); its values and GREEN/AMBER/RED status come from
  the same `run_kpi` the Data Analyst uses, so an alert and an answer always agree.
- **Units**: store ids within the owner's access, or none for all of them (then it follows the owner's access as it
  changes). `each` checks every store on its own; `overall` checks the KPI rolled up across them. Access is resolved
  again on every check; an alert never widens it.
- **Condition**: `above` / `below` a value (in the KPI's unit), `status` (e.g. RED, or AMBER and RED), `rises` /
  `falls` by a percentage or by points vs the window before.
- **Window**: the latest complete fiscal week, or the latest N weeks together. **Cadence**: daily, weekly (Monday) or
  monthly (the 1st), at `ALERTS_RUN_HOUR` in the owner's timezone. **Channels**: in the app always, plus email and the
  chat channel.

**Firing**: an event is recorded once per rule version, window and set of breaching stores, so a check that sees the
same breach again stays quiet, and editing what a rule watches lets it fire again. Each event stores the governed
driver-tree walk for its KPI and the worst breaching store over the window (headline and root causes), when a tree
covers the KPI: "Shrink % of sales 3.4% vs 1.4% (+2.0 pts) ... vs other stores. Root cause: loss rate within
categories". "Why did this happen?" asks the copilot in a new chat ("Why was Shrink % of Sales 3.4% at S104 ... in
fiscal weeks 27-39?"), which the Diagnostic Analyst answers with the interactive tree; the chat is linked to the
notification.

**Delivery** ([alerts/notify.py](BE/src/insights_copilot/alerts/notify.py)): a `Notifier` port with an SMTP email
adapter and a chat-webhook adapter (Teams hosts get an Adaptive Card; Slack, Google Chat and others a text message).
Webhook URLs are personal settings, so only https URLs on `ALERT_WEBHOOK_HOSTS` are ever called, and the URL is
never shown back in full. Settings > Notifications: alert emails on/off, the chat channel webhook, quiet hours (email
and chat held until they end; in-app is never held) and a test message per channel. Locally, `make mail` starts
Mailpit (an inbox at http://127.0.0.1:8025).

**Scheduler** ([alerts/worker.py](BE/src/insights_copilot/alerts/worker.py)): a `Scheduler` port; the default runs
the job every `ALERTS_TICK_SECONDS`, and a managed scheduler (cron, a cloud scheduler) can call the same job instead.
Several instances can run side by side (rules and deliveries are leased with `FOR UPDATE SKIP LOCKED`). Its heartbeat
is in Redis and on the admin screen. Automated insights (roadmap theme 3) are meant to share it.

**Admins** (Alerts tab): every alert with its owner, the rule in words and the words it was asked in, last result,
times fired, failed deliveries and next check; pause, resume, delete or check any of them (a check runs as the
owner); the notifications each one sent with their delivery log, and its change log (`app.alert_audit`: created,
edited, paused, resumed, deleted, checked, by whom). On top: the scheduler's heartbeat, the channels set up and
"run due checks now".

**Try it** (district manager `laura.mitchell`): "Tell me when shrink at S104 goes above 3% over the quarter" (fires
on its first check) · "Weekly, let me know if any of my stores is RED on sales vs plan" · "Alert me every day if
labor cost % at S103 goes above 12%" · "Check it daily instead" · "Pause that alert" · then open the bell and "Why did this happen?".

## Governance & agent observability

Signing in as an admin (`make set-password U=platform.admin` first) opens the governance screen. Its tabs:
Usage, Agent traces, Verified queries (see [below](#verified-queries-known-good-sql)), Models (the predictive model
registry, see [What-if simulation & forecasting](#what-if-simulation--forecasting)) and Users (accounts, today's credits, add
user, reset password, per-user allowance). Admin access is an
application *role* (`app.user_roles`, seeded from the pack's `security/app_roles.csv`), not a persona: an admin
has no data scope and no chats. Every `/api/admin/*` route checks the `platform_admin` role.

**Usage** (Postgres, `app.v_chat_turns`: one row per assistant reply and the question it answers):
- **Filters:** time range, user and persona.
- **Totals:** chat turns, conversations, users, latency (avg, p50, p95), failed turns, turns with tool
  errors, 👍/👎, tokens, and the share of turns that have a trace.
- **Turns per day**, stacked by persona.
- **By user:** select a row to see that user's turns.
- **Agents & tools:** calls, errors, average and p95 latency per agent and tool, from the tool-call audit.

**Agent traces.** Every chat turn, newest first. You can filter to failed turns, turns with tool errors,
or turns rated 👎. Opening a turn shows:
- **Trace:** a span waterfall across all services. Select a span to see its inputs, outputs, attributes
  and errors. LLM calls are shown as the chat sent to the model, with its tool calls and token usage.
- **Answer & sources:** what the user saw, which sources were cited, and the assessments on the trace.
- **Audit log:** `app.tool_calls`, with the exact SQL and store scope of each data access.

There are links to the trace and to the whole conversation in the MLflow UI. Deep links work, e.g.
`#/admin/traces/<assistant message id>`.

### How tracing works ([observability.py](BE/src/insights_copilot/observability.py))
```
chat_turn                              [API]   question in; answer, sources, charts out
├─ Copilot · LLM                               messages, tool calls, tokens
├─ ask_data_analyst                            delegation; W3C traceparent in the A2A message metadata
│   └─ Data Analyst                    [A2A]
│       ├─ Data Analyst · LLM
│       ├─ run_sql                             the result as the agent saw it (summarised)
│       │   └─ mcp.run_sql             [MCP]   traceparent in the MCP request `_meta`; resolved store
│       │                                      scope, full result, SQL
│       └─ Data Analyst · LLM
├─ ask_knowledge_advisor → Knowledge Advisor → LLM, search_knowledge → mcp.search_knowledge, …
├─ ask_viz_designer → Visualization Designer → LLM, submit_chart (validation verdict)
└─ Copilot · LLM                               the final answer
```
- **One trace per turn.** Each of the six processes sends its own spans to the same MLflow server, which
  joins them by trace id.
- **Linking.** The trace id is stored on the assistant message (`metadata.trace_id`). MLflow sessions
  are conversations and MLflow users are usernames.
- **Feedback.** 👍/👎 is attached to the trace as a `user_rating` assessment from that user. A changed
  vote overrides the earlier one, so ratings can drive evaluation in MLflow.
- **Explicit spans.** LLM and tool spans are created explicitly, not through LangChain autolog.
  Autolog's inline tracer nests each LangGraph step under the previous one, and without inline mode our
  cross-service spans can't attach to the tool call that made them.
- **Remote spans.** MLflow's helper for remote spans drops them when the request scope closes before
  the background exporter runs, and when parallel calls share a trace. `continue_trace` flushes before
  closing and reference-counts parallel calls.
- **Safe to turn off.** Tracing is on when `MLFLOW_TRACKING_URI` is set (default
  `http://127.0.0.1:5050`) and the server answers at startup. Otherwise every helper is a no-op.
  Spans are exported in the background, so tracing doesn't add latency to a turn.

**MLflow server.** `make infra` starts it on `127.0.0.1:5050`, from [infra/mlflow](infra/mlflow/). It
has no authentication, so it is bound to localhost. Its metadata lives in its own `mlflow` database on
the same Postgres, created on first start. `make mlflow` opens the UI. Traces contain prompts, tenant
data rows and SQL, so put the server behind the same access controls as the database in any shared
deployment.

## Verified queries (known-good SQL)

Questions that were answered well once shouldn't need new SQL each time. Agent-written SQL that worked becomes a
*verified query*: reviewed, named and parameterised by an admin, then reused by the Data Analyst. Answers built on
one are faster, cheaper and consistent, and say so with a **✓ verified** badge.

```
 👍 on an answer ──► each run_sql result it cites ────┐         admin flags a run_sql call in a turn's audit log
                                                     ▼                       │
            app.verified_queries  status: candidate (one per distinct SQL; evidence in verified_query_sources)
                                                     │  Governance → Verified queries: name, example questions,
                                                     ▼  :parameters (✨ Draft with AI), check & test run, approve
            status: approved, version + 1, questions embedded (app.verified_query_examples, pgvector)
                                                     │
 Data Analyst ─ preloaded: matches for the request (search_verified_queries, cosine ≥ VERIFIED_QUERY_MIN_SIMILARITY)
             └─ run_verified_query(query_id, {store_id: "S103", first_week: 31, ...}) ─► guard ─► RLS ─► rows [D#]
```

- **Candidates.**
  - A 👍 adds the agent SQL that the answer *cites* (cited `run_sql` results only; KPIs are already governed, file
    queries and reused sources are skipped). Changing the vote to 👎 withdraws it.
  - An admin can also open any turn under *Agent traces* → *Audit log* and click **⚑ Propose as verified query** on a
    `run_sql` call.
  - The same SQL from several answers is one candidate with all of them as evidence. **Import 👍 answers** adds every
    earlier 👍 (idempotent).
- **Review** (Governance → *Verified queries*; candidates with the most evidence first):
  - **✨ Draft with AI** proposes a name, 4-6 example questions and the template with parameters
    (prompt `copilot.verified_query_draft` in the registry). Nothing is saved until the admin approves.
  - **Template:** the SELECT with `:name` placeholders. Parameter types: `text`, `integer`, `number`, `date`,
    `text_list` (used as `IN (:x)` or `= ANY(:x)`). A parameter without a default must be supplied.
  - **Check & test run:** the template passes the SQL guard, every placeholder has a parameter and vice versa, and
    hard-coded store ids are flagged (the query would only work for users who can see them). The test run uses the
    least-privilege role and row-level security of the user whose answer it came from.
  - **Approve** embeds the questions (plus name and description) and serves the query; each approval is a new
    version. An approved query changes only through *Save & approve*. *Retire* stops serving it; *Reopen* sends it
    back to the queue. Personas can be restricted per query.
- **Use.** Before the Data Analyst's LLM starts, the tenant-data MCP server's `search_verified_queries` finds the
  approved queries closest to the request (at most `VERIFIED_QUERY_MATCHES`, above `VERIFIED_QUERY_MIN_SIMILARITY`)
  and they are listed in its prompt. It runs a match with `run_verified_query`, setting parameters from the request
  ("September" → weeks 31-35). Values are checked against their types and inserted as typed SQL literals (never
  pasted as text), then the SQL goes through the same guard, read-only role and row-level security as `run_sql`.
  Governed KPIs come first: when the request names a KPI from the catalog (its name, or the acronym in its name),
  the same step tells the analyst to answer it with `run_kpi`, and a verified query is used only when it answers
  the same measure at the same grain (a breakdown by category doesn't answer a request for the overall figure).
- **Badge.** The result cites like any data source (`[D1]`), with **✓ verified** in the sources panel and the query
  name on its SQL.
- **Measured.** Every use is a `run_verified_query` row in `app.tool_calls` (query id, parameters, exact SQL, store
  scope). The tab shows each query's uses and the 👍/👎 its answers got (`app.v_verified_query_usage`), and the
  *verified hit rate*: the share of Data Analyst answers in the last 30 days that used a verified query. A 👎 on a
  verified answer is the signal to look at that query again.

## Answer cache

Store and district managers ask the same few questions every week, and the data doesn't change in between. The first
question of a chat is looked up in `app.answer_cache` before any agent runs. A hit copies the earlier answer (text,
charts, sources) in about a second, with no LLM calls and no credits. The answer shows **⚡ Answered earlier today at
3:42 PM** with a **Refresh** link that answers the question anew and replaces the cached answer.

```
 first question of a chat, no files ─► embed + distinguishing terms ─► lookup ── hit ─► copy the answer (audited)
                                                                        └─ miss ─► normal turn ─► store it
```

**What makes a hit** (all of them):
- **Same data scope:** tenant, persona and exactly the same stores, so answers are only shared between users entitled
  to the same data. An answer that mentions its original asker by name is only reused for that user.
- **Same versions:** model, data version, use-case profile, and every registry prompt version the answer used must
  still be the one served. The data version is a fingerprint of writes to the tenant tables and the KPI and persona
  definitions (Postgres statistics), so any load or edit invalidates every cached answer.
- **Same question:** embedding similarity of at least `ANSWER_CACHE_MIN_SIMILARITY` (0.9) **and** exactly the same
  distinguishing terms: numbers, months and periods, ranking words (top, worst), question words (why, what),
  comparisons (vs plan), and the domain vocabulary (stores, KPIs, categories, products, vendors, SOPs).
  Embeddings alone aren't enough: "why did conversion dip in late August?" vs "... late September?" scores 0.97,
  higher than a real paraphrase (0.91), and "top 5" vs "bottom 5" scores 0.93. A doubtful case misses, which only
  costs a normal answer.
- **Fresh:** younger than `ANSWER_CACHE_TTL_HOURS` (24) and not invalidated.

**Never cached:** follow-up questions (their meaning depends on the conversation), chats with files, answers with no
sources (greetings, clarifications), answers where an agent failed, turns that created files, answers with model
estimates (an admin may disable or revoke the model), and eval runs (`make eval` never reads or writes
the cache, so it measures the system).

**Invalidation:** a 👎 on the answer or on a cached copy of it; **Refresh**; a data, prompt, model or profile change;
the TTL; or *Flush* on the admin Usage tab.

**Governance:** a cached answer is saved like any other (`stop_reason = cache`, `metadata.cache` names the source
answer and similarity) and records an `answer_cache` row in `app.tool_calls` with the user's store scope, so the
audit shows who saw which data. The Usage tab shows the share of turns answered from the cache and the live entries;
Agent traces tags those turns **⚡ answer cache**. `chat_cli.py --cache use|refresh|off` and the API's
`"cache": "use" | "refresh" | "off"` choose per question.

## Evaluation

`make eval` runs the regression suite: 298 questions in 140 multi-turn conversations across 45 scenarios (data,
SOPs, diagnoses, forecasts and what-ifs, generated files, uploads, security, robustness), asked as the three users
and rated Very easy to Very difficult. The set is a folder of CSVs in the pack, [usecases/retail/eval/golden_set/](usecases/retail/eval/golden_set/)
(questions, scenarios, difficulty levels, users, reference); its Very easy rows carry the exact expected answer, re-checked against the data by `make eval-check`. Each answer is
graded against the set and the run is logged to MLflow with three headline
metrics: `accuracy` (0-100), `latency_p50_s` and `cost_per_question_usd`. Each run gets its own MLflow
experiment (`retail-insights-copilot-eval/<run name>`) holding the run and its chat-turn traces, so the app
experiment keeps real usage only. The traces carry the eval assessments, and `failures.md` shows what went wrong for each failing question and at which stage. See
[eval/README.md](eval/README.md).
