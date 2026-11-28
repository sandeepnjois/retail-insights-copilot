# Retail Insights Copilot

A persona-aware chat assistant for retail field leaders. Store managers and district managers
ask questions in plain language about their **structured operational data** (sales, traffic,
inventory, labor, plan) and the **org standards** in their SOPs, and get grounded insights with
conversation history.

> **Status: Phase 1 — working chat system.** React chat UI → FastAPI (SSE) → LangGraph Copilot
> orchestrator → A2A specialist agents → MCP servers → Postgres (row-level security, pgvector), with
> Redis for conversation context. See [Chat system](#chat-system).

## Business Scenario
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
retail-insights-copilot/
├── data/
│   ├── data_dictionary.md          # ERD, grains, columns, reconciliation rules, RLS model
│   ├── structured/                 # silver-layer tables (CSV)
│   │   ├── dim_store.csv  dim_product.csv  dim_employee.csv
│   │   ├── fact_store_daily.csv  fact_sales_weekly.csv
│   │   └── fact_inventory_weekly.csv  fact_sales_plan.csv
│   ├── security/user_access.csv    # user → store entitlements (RLS)
│   ├── kpis/kpi_catalog.yaml       # 10 governed KPI definitions with SQL + thresholds
│   └── sops/
│       ├── store_manager/          # SOP-SM-001 Inventory & OOS · SOP-SM-002 Labor & Productivity
│       └── district_manager/       # SOP-DM-001 WBR & Performance · SOP-DM-002 Shrink & Margin
├── BE/                             # backend (uv project, Python 3.12)
│   ├── db/tenant/                  # 001 schema · 002 SOP knowledge base (pgvector) · 003 RLS + agent role
│   ├── db/app/                     # 001-004 migrations + seed/personas.yaml (prompts, pinned KPIs)
│   ├── scripts/                    # generate/validate data, loaders, run_backend.py, chat_cli.py
│   └── src/retail_insights_copilot/
│       ├── api/main.py             # FastAPI: sessions, history, SSE turns, feedback, audit
│       ├── chat/                   # service (one turn), repository (Postgres), context_cache (Redis)
│       ├── copilot/                # orchestrator (LangGraph) + A2A client
│       ├── agents/                 # A2A specialists: data_analyst, sop_advisor (LangGraph + MCP)
│       ├── mcp_servers/            # MCP: tenant_data (KPIs + guarded SQL), sop_knowledge (hybrid search)
│       ├── security/               # service auth + user scope, SQL guard
│       └── rag/sops.py             # SOP chunking + embedding
├── FE/                             # React 19 + Vite + TypeScript chat UI
├── scripts/                        # repo tooling: gen_db_docs.sh, erd/
└── docker-compose.yml              # Postgres 17 + pgvector, Redis 7
```

## Quick Start
```bash
docker compose up -d --wait                    # Postgres (pgvector) :5433 + Redis :6380
cp .env.example .env                           # fill in passwords + LLM_GATEWAY_API_KEY
cd BE && uv sync
uv run python scripts/load_tenant_data.py      # data + SOP embeddings + RLS
uv run python scripts/load_app_data.py --demo  # app schema, users, KPIs, demo chats
uv run python scripts/run_backend.py           # MCP x2, A2A agents x2, API :8010 (one command)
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
**Schema docs** live in [docs/db/](docs/db/) and are generated from the live database:
- **[docs/db/index.html](docs/db/index.html): interactive ERD explorer.** Both schemas in one
  self-contained, offline page. Pan and zoom, drag tables, click a table to highlight its
  relationships and see its columns, comments, indexes and constraints, focus on a table's
  neighbours, search across tables, columns and comments, and switch between all columns, keys only
  and names only. Deep links work, e.g. `index.html#app.users`.
  - In VS Code: run the task **DB: serve schema explorer**, then **Simple Browser: Show** with
    `http://127.0.0.1:8765`. You can also open the file in any browser.
- **[docs/db/tenant](docs/db/tenant/README.md) and [docs/db/app](docs/db/app/README.md):**
  Markdown reference pages with SVG diagrams, produced by [tbls](https://github.com/k1LoW/tbls).

Descriptions come from the `COMMENT ON` statements in the DDL. The app schema's soft references
into tenant tables are declared in [.tbls/app.yml](.tbls/app.yml) and drawn as dashed lines.
```bash
scripts/gen_db_docs.sh        # regenerate after a schema change (uses local tbls, else Docker)
scripts/gen_db_docs.sh diff   # exit non-zero if docs/db is out of date with the live DB
```

- **tenant** ([BE/db/tenant/](BE/db/tenant/)) is disposable. The loader drops and reloads it,
  including `sop_documents` / `sop_chunks` (SOP sections embedded with pgvector) and the RLS policies.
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
         ├─< user_data_access   (user → store_id; source of truth for RLS)
         ├── user_preferences   (custom instructions, response style)
         └─< conversations ─< messages ─< tool_calls        (audit: exact SQL + store scope)
                   │  (user_id, persona_id) → user_personas
                   └── current_leaf_message_id ─┘  └─< message_feedback (👍/👎)
```
The chat model works like Claude and ChatGPT:
- **Messages form a tree.** `parent_message_id` links each message to the one before it. Editing a
  user message or regenerating a reply creates a *sibling*. `conversations.current_leaf_message_id`
  marks the branch on screen, and `app.get_thread(conversation_id)` returns that branch root-first,
  with `sibling_index/sibling_count` for the `< 2/3 >` arrows.
- **The root is the system message.** It is the persona's prompt rendered for this user and
  snapshotted at the start of the conversation, so later prompt edits never rewrite history.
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
                                │  └─ Postgres app.*: conversations, message tree, tool-call audit
                                ▼
                     Copilot orchestrator (LangGraph; the LLM decides which agents to use)
                        ├──A2A (SSE)──► Data Analyst :9101 ──MCP──► tenant-data :8101 ──RLS──► tenant.*
                        ├──A2A (SSE)──► SOP Advisor  :9102 ──MCP──► sop-knowledge :8102 ─► tenant.sop_chunks
                        └──A2A (SSE)──► Visualization Designer :9103 (writes + validates Vega-Lite specs)
```

**No fixed workflow.** Every agent is the same small LangGraph loop (`agent ⇄ tools`). The LLM picks
the tools, the order and when to stop. The orchestrator's tools are the two A2A agents, discovered from
their Agent Cards (`/.well-known/agent-card.json`). The specialists' tools are MCP tools:

| MCP server | Tools |
|---|---|
| `tenant-data` | `get_data_catalog`, `list_kpis`, `run_kpi`, `run_kpi_by_week` (governed SQL from `app.kpi_definitions`), `run_sql` (agent-written SELECT) |
| `sop-knowledge` | `list_sops`, `search_sops` (pgvector cosine + full-text, RRF fused), `get_sop_section` |

**Visuals (LLM-designed).** Every Data Analyst reply that returns 3 or more rows goes to the
Visualization Designer agent, which runs in parallel while the answer streams. Its LLM writes a full
**Vega-Lite v6** spec: it chooses the chart type, encodings, transforms, layers and target rules.
It then calls `submit_chart`, which validates the spec and returns any errors so the agent can fix them
and resubmit. The validator ([vizspec.py](BE/src/retail_insights_copilot/agents/vizspec.py)) enforces:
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

**Personas and sessions.** A landing page shows one tile per persona. District and store personas are
visually distinct: district in indigo, store in green. In the sidebar, Pinned chats sit above Recent
(lazy-loaded). Each chat has a ⋮ menu with Pin/Unpin, Rename (inline) and Delete (with confirmation).

**Citations.** Every MCP result carries a citation: tables plus SQL for data, SOP id plus section for
policy. Each one gets an id (`[D1]`, `[S2]`) that the model cites inline. The UI renders the ids as
chips that open the sources panel (tables, generated SQL, SOP excerpts). Citations are collected from
tool results, never from the model's memory.

**Security, in layers.** The API authenticates the user (dev: `X-User` header). Each service hop
carries an internal bearer token, and the user id and persona travel as headers, never set by the LLM.
The MCP server resolves the user's stores from `app.user_data_access` itself. Agent SQL then goes through
four checks:
1. A sqlglot guard: one SELECT, only tenant tables, no `set_config` or `pg_*` functions.
2. The `copilot_agent_ro` role: SELECT-only and read-only, with a statement timeout.
3. A READ ONLY transaction with `SET LOCAL app.allowed_stores`.
4. Postgres RLS on every store-scoped table. SOPs are also filtered by persona.

**Conversation continuity** ([BE/src/retail_insights_copilot/chat/context_cache.py](BE/src/retail_insights_copilot/chat/context_cache.py)):
- **Source of truth:** Postgres. Redis is a disposable hot window holding the last
  `CHAT_CONTEXT_MESSAGES=5` messages, written through after each message is saved.
- **Expiry:** a sliding TTL (`CHAT_CONTEXT_TTL_SECONDS=18000`, 5h) is refreshed on every read and
  write. On a miss (expired or evicted), the window is rebuilt from `app.get_thread`.
- **Coherence:** the cache records the leaf message it ends at. If a new message's parent differs
  (edit, regenerate, another device), the window is treated as stale and rehydrated.
- **Concurrency:** a per-conversation Redis lock prevents two generations racing on one thread.
- **Debug view:** `GET /api/conversations/{id}/context` shows what the next turn will see.

**SSE events** (`POST /api/conversations/{id}/messages`): `turn.started` (includes the context
source), `agent.step` (delegations and nested MCP tool calls), `answer.delta`, `answer.reset`,
`answer.completed`, `conversation.title`, `error`, `done`. The turn runs as a background task, so a
disconnected browser doesn't lose the answer.

**Try it without the UI:**
```bash
cd BE
uv run python scripts/chat_cli.py "How did my store do against plan last quarter?"
uv run python scripts/chat_cli.py --user laura.mitchell "Which stores need my attention?"
uv run python scripts/chat_cli.py --conversation <id> "Why, and what does the SOP require?"
```

**Model.** `LLM_MODEL_ID` in `.env` (default `openai/gpt-4.1-mini`, via llmgateway.io).
`openai/gpt-4.1` gave noticeably better root-cause analysis in testing, at higher cost.

