# Insights Copilot: Vision & Roadmap

## Vision

An enterprise analytics copilot that feels like part of the client's own working environment. Field and
head-office leaders ask in plain language and get governed, explainable answers. They also get help that
goes beyond the question asked:

- **Reactive:** answers to questions about their data, standards and documents. *(today)*
- **Diagnostic:** *why* a KPI moved, traced down a defined driver tree.
- **Predictive:** *what will happen*, and *what if* we change something.
- **Proactive:** insights and alerts that arrive without being asked.
- **Productive:** reports, decks, dashboards, and actions in the systems they already use.

All of this runs on any cloud and any tool stack, behind enterprise-grade security.

The longer-term goal is **decision intelligence**. The copilot becomes an **enterprise context engine**: it
draws on structured, semi-structured and unstructured sources (operational data, BI semantic models,
SOPs, documents, email, news and feeds) to recommend decisions, with the evidence, the expected impact and
the action to take.

It is a **core solution that fits into each client's ecosystem**. It works with their data layer (e.g. a
medallion lakehouse), reuses the KPIs already defined in their BI tools, embeds the reports they already use,
and connects to their systems. The same core can run as a hosted, multi-tenant service or be deployed inside
the client's own cloud, so it is quick to implement wherever the client is.

---

## Where we are today

| Area | Shipped |
|---|---|
| Chat | Persona-aware chat (store and district managers), streaming answers, Stop (cancels the agents, keeps and audits what was done), queue questions and steer the answer while it is written, history as a message tree (edit/regenerate), pinned and recent sessions, a Redis context window |
| Agents | A LangGraph orchestrator delegates over **A2A** to specialist agents: Data Analyst, SOP Advisor, Document Analyst, Visualization Designer and Report Builder. Each uses **MCP** tools |
| Data | Governed KPIs (`app.kpi_definitions`), guarded LLM-written SQL (sqlglot guard, read-only role, Postgres row-level security by store) |
| Knowledge | SOP retrieval (pgvector + full-text, RRF) with section citations |
| Your files | Uploads (PDF, PowerPoint, Word, Excel, CSV, text) stored in S3-compatible storage. Text is searchable; spreadsheets are queried with sandboxed DuckDB SQL. A per-user library |
| Answers | Inline citations (`[D#]` data, `[S#]` SOP, `[U#]` uploads), LLM-designed Vega-Lite charts, data cards, CSV export |
| Assistance | "Ask next" follow-up questions; inline completion of domain terms and past questions; voice in (STT) and out (TTS) |
| Governance | Admin screen: usage dashboard, an MLflow trace of every turn across all services, a tool-call audit with the exact SQL and store scope, 👍/👎 linked to traces |
| Answer cache | A chat's first question, asked again in the same data scope, is answered from an earlier answer in about a second with no LLM calls, while data, prompts and model are unchanged; similar wording alone isn't enough (distinguishing terms must match). Marked in the chat with a Refresh link (theme 26) |
| Verified queries | Agent SQL behind 👍 answers or flagged by admins goes to a review queue. Admins name, parameterise (with an LLM draft), test-run and approve it; the Data Analyst reuses approved queries instead of writing SQL, shown with a "verified" badge, and the hit rate and 👍/👎 per query are tracked (theme 9) |
| Generated outputs | "Make a deck of this", "export that to Excel", "write this up as a PDF": the Report Builder turns a conversation into DOCX, PDF, Markdown, PPTX (native charts, speaker notes), XLSX, CSV, infographics and AI images, checked against the data the user saw, branded from the profile, kept in the file library (theme 5) |
| Driver-tree diagnosis | "Why were sales down in weeks 29-32?": a Diagnostic Analyst walks the organisation's governed KPI driver trees (net sales, margin, labor, shrink) the same way every time: attribution of the change to each driver, the segments where it sits, root causes with confidence, shown as an interactive tree; admins manage the trees (theme 2) |
| What-if & forecasts | "What if we cut weekday labor hours by 10%?", "what will sales be next month?": predictive models hosted outside the copilot are registered by admins (endpoint, personas, on/off, health, test runs) and run by a Scenario Analyst agent over a `models` MCP server; estimates are cited as `[M#]` with their range and caveats (theme 1) |
| Alerts | "Tell me when shrink at S104 goes above 3%", "weekly, if any store is RED on sales vs plan": alerts set in chat compile into governed rules on governed KPIs, checked on a schedule under the owner's access, explained by the KPI's driver tree, delivered in the app, by email and to Slack / Teams / Google Chat with quiet hours; a bell with notifications and "why did this happen?"; admins see and manage every alert (theme 4) |
| Settings | A Settings panel: theme, density, font and text size; answer length, number format, a default focus, custom instructions and showing the queries; dictation language, read-aloud voice and speed, auto read-aloud and the live-voice voice; a default profile. They reach the prompts, voice calls, UI and the answer-cache key (theme 7) |
| Prompts | Generic agent prompts versioned in the MLflow Prompt Registry, editable without a deploy. Use-case and persona specifics are variables from a use-case profile and a per-user session context in Redis. Every trace is linked to the prompt versions it used |
| Use-case packs | The platform names no domain: each client is a pack in `usecases/<name>/` (tenant DDL + data, KPIs, knowledge documents, personas, driver trees, wording, theme, eval set) with a binding that maps the generic scope unit, period and knowledge base onto its tables; `USECASE` selects it, a guard test keeps domain words out of platform code. `usecases/retail/` is the reference pack |

See the [README](README.md) for how each piece works.

---

## Principles for what comes next

1. **Governed before generated.** Prefer approved definitions (KPIs, driver trees, verified queries)
   over improvised SQL. Generate only when nothing governed fits, and keep a path to approve what
   worked.
2. **Explainable by default.** Every number traces to its source, query and scope. Every
   recommendation says why.
3. **Agnostic by design.** Cloud, model provider, database, vector store, object store, orchestration
   framework and identity provider are all replaceable adapters (see
   [Architecture](#12-platform-agnostic-architecture-ports--adapters)).
4. **Secure and private.** Users see only what they're entitled to. Personal data is minimised and
   redacted. Everything an agent does is audited. Every input, tool call and answer passes through
   guardrails (see [Guardrails](#35-guardrails)).
5. **Meet users where they work.** Answers can become decks, dashboards, alerts and actions in the
   tools they already use.
6. **Fit the client's ecosystem, don't replace it.** Reuse their data layer, the KPI logic in their BI
   tools, and their reports, so the copilot becomes the one place to work with all of them.
7. **Live data by default.** Data keeps arriving and gets corrected. No feature assumes a fixed period, a
   one-off load or data that never changes: periods are resolved from the calendar and the latest data
   loaded, and every answer can say how fresh its data is (see [Live data](#38-live-data-incremental-loads-change-data-capture-and-freshness)).

---

## Roadmap themes

Each theme lists what it is, why it matters, how it fits the current architecture, and open questions.

### 1. What-if simulation & forecasting (predictive) ✅ first increment shipped
- **What:** "What will sales look like next quarter?", "What if we cut weekday labor hours by 10%?",
  "If out-of-stocks drop to 3%, what does conversion do?"
- **Shipped:**
  - A **model registry** on the admin screen (Models tab). Models are deployed and hosted outside the copilot; admins
    register an endpoint URL, grant it to personas, switch it on or off, health-check it, test-run it and see its
    runs and feedback. Every change is logged. Nothing is loaded from model files.
  - An **API contract**, `ric-model/v1` ([docs/model-contract.md](docs/model-contract.md)): a self-describing
    endpoint (input JSON Schema, version, model card), `/health` and `/predict`, returning a table with intervals,
    a summary, assumptions and warnings. MLflow / Databricks serving endpoints are supported through a second
    protocol adapter; other platforms are one adapter each.
  - A **`models` MCP server** (`list_models`, `describe_model`, `run_model`) that offers only enabled models granted
    to the user's persona, validates inputs against the model's schema and limits the data scope to the user's stores.
  - A **Scenario Analyst** agent that turns a question into model inputs, runs each scenario and reports the estimate
    with its range, baseline and caveats. The orchestrator offers it only when the persona has a model.
  - Estimates are their own source type (`[M#]`), with an Estimate badge on data cards, the model's warnings in
    Sources, and forecast charts that show actuals, forecast and the interval band.
  - Three models on a reference host: a weekly sales forecast (statistical baseline with prediction intervals), a
    labor-hours what-if and an in-stock what-if (effects learned from the data, with honest "no measurable effect"
    and out-of-range warnings).
- **Next:**
  - Save and compare scenarios side by side ("10% vs 15% cut"), and pin a scenario to a report or deck (theme 5).
  - Driver-based simulation over the driver tree (theme 2): change a driver, see every KPI above it move.
  - ML forecasts with seasonality once more history is loaded, versioned and evaluated in MLflow (a backtest gate
    before a new version is served), and model monitoring (forecast vs actuals as weeks arrive).
  - Per-tenant model endpoints and quotas; persona-specific defaults for model inputs.
- **Builds on:** the driver tree (theme 2) for driver-based simulation, and the semantic layer
  (theme 10) for consistent inputs.
- **Open questions:**
  - ~~Which model families come first?~~ A statistical baseline with stated uncertainty first; ML where the data
    supports it.
  - How do we show uncertainty to non-analysts? Today: a range next to every headline number and a band on forecast
    charts. To test with users.
  - ~~How do we let clients bring their own models?~~ Register an endpoint that speaks the contract (or MLflow
    serving), grant it to personas.

### 2. Diagnostic analysis with a KPI driver tree ✅ first increment shipped
- **What:** a governed hierarchy of how each primary KPI breaks down into secondary and tertiary
  drivers. For example: net sales = traffic × conversion × ATV; ATV = units per transaction × average
  unit retail; conversion is driven by in-stock, staffing and queue time. Why-questions are answered
  by walking that tree: the persona's tacit diagnostic know-how, written down once and applied the same way
  every time.
- **Shipped:**
  - **Driver trees as governed blueprints** (the pack's `driver_trees/*.yaml`, registry `app.driver_trees`): sources and
    dimensions, nodes with governed measures, identity decompositions (multiplicative, additive, mix/rate),
    influence drivers with an expected effect, materiality thresholds, the analyst's guidance and SOP references,
    and a policy for which branches to follow. Four trees: net sales, gross margin, labor cost and productivity,
    shrink.
  - **A deterministic walk** (diagnostics engine): baselines (previous weeks, rest of the period, explicit weeks,
    peer stores) with sums scaled to the focus period; LMDI attribution for multiplicative nodes and exact mix/rate
    splits for ratio KPIs; influence drivers checked for direction and week-by-week co-movement; segment drills
    ranked by explanatory power with hotspots drilled once more; root causes with their path, share of the change
    and a confidence grade; offsetting drivers walked too; the KPI against every baseline and the plan.
  - A **Diagnostic Analyst** agent over a `diagnostics` MCP server (`list_driver_trees`, `diagnose`, `drill_driver`,
    `driver_trend`), offered only when the persona has an enabled tree; queries pass the SQL guard and run under
    row-level security.
  - The answer shows the **walked tree as an interactive diagram** (path, offsets, influence links, root-cause chips,
    per-node detail with guidance, segments and SOP references), with evidence tables the Visualization Designer can
    chart.
  - A **Driver trees** admin tab: blueprint diagrams, persona grants, on/off, usage and feedback, test runs, and YAML
    editing validated by schema, SQL guard and a dry run, versioned with a change log.
- **Next:**
  - **Capture a tree in conversation:** a persona describes how they diagnose a KPI ("first I check traffic, then
    ..."), the copilot drafts the tree against the semantic layer, test-runs it on past weeks, and an admin approves it.
  - Plan-based decomposition where drivers have a plan (transactions, labor hours), and year-over-year baselines once
    there is more history.
  - Tune thresholds from feedback: track which root causes users accept (👍/👎, actions taken) per tree and node, and
    suggest materiality and share thresholds; statistical significance for influence links with longer history.
  - Multi-dimensional root causes (segment combinations, as in Squeeze / PSqueeze) and event annotations (theme 24)
    as explanations ("power outage on 2026-09-22").
  - Link each root cause to the SOP section that governs it automatically, and feed driver trees into automated
    insights (theme 3), alerts (theme 4) and driver-based what-if simulation (theme 1).
  - Store trees in the semantic layer (theme 10) so node measures reuse governed metric definitions.
- **Open questions:**
  - Who owns a tree: one per KPI for the organisation, or persona-specific variants of the same KPI?
  - How much may the agent deviate from the tree (extra drill-downs) before a diagnosis stops being governed?

### 3. Automated insights (proactive)
- **What:** a scheduled engine that scans each user's scope and publishes a ranked, bulleted feed
  ("📉 S103 conversion fell for 3 weeks; driver: weekday coverage"). Each item opens a chat with
  the context loaded.
- **How:**
  - The alert scheduler (port: `Scheduler`, shipped with theme 4) runs detectors: threshold breaches, anomalies,
    trend changes, peer outliers and plan gaps. Delivery reuses the alerts' Notifier port and the bell.
  - Detectors run over governed KPIs and the driver tree. An LLM ranks, deduplicates and writes up
    the findings, with citations as in chat.
  - New table `app.insights`, with read and dismiss state and feedback so the ranking learns.
  - Shown on the welcome screen and in dashboards, with optional email or Teams digests.

### 4. Alerts ✅ first increment shipped
- **What:** users set alerts in natural language ("tell me when shrink at S104 goes above 3%", "weekly if any store
  is RED on sales vs plan"). Each alert compiles into a governed rule.
- **Shipped:**
  - **Alerts in the user's words**: the orchestrator's `set_alert` / `edit_alert` / `change_alert` tools turn "tell me when ...",
    "let me know if ... drops 10%", "pause that alert" into a rule on a KPI from the governed catalog: units within the
    user's access (or all of them), above / below a value, a RED / AMBER status, or a rise / fall vs the previous
    window, over the latest N weeks, daily / weekly / monthly, on chosen channels. It is checked once right away and
    shown as a card under the answer. A form under the bell does the same.
  - **Governed checks**: `app.alert_rules` (migration 020), checked by an **alert scheduler** process (a `Scheduler`
    port; an interval loop by default, safe to run several) through the same `run_kpi` and driver-tree tools the chat
    uses, under the owner's row-level security, resolved again on every check. An event is recorded once per rule
    version, window and set of breaching stores.
  - **Why it fired**: each event carries the KPI's driver-tree walk over the window (deterministic, no LLM), and
    "Why did this happen?" opens a chat with the why-question, linked to the notification.
  - **Delivery** through a `Notifier` port: in-app (the bell, with unread count), email (SMTP) and chat-channel
    webhooks (Slack, Teams with an Adaptive Card, Google Chat; https hosts on an allow list), with quiet hours,
    retries and a delivery log. Settings > Notifications holds the person's channels.
  - **Admin**: an Alerts tab with everyone's alerts, owners, results, deliveries and change log; pause, resume,
    delete, check as the owner, run due checks now; the scheduler's heartbeat and the channels set up.
- **Next:**
  - Digests: one message a day or week with every alert that fired, instead of one per alert.
  - Mobile push and a Teams / Slack app (actions in the message: snooze, open, acknowledge), through the Notifier port.
  - Alerts on driver-tree nodes and on anomalies (a move outside the usual range) rather than fixed thresholds, shared
    with automated insights (theme 3).
  - Acknowledge and snooze, and turning a fired alert into a tracked action (theme 27).
  - Data-arrival triggers (check when the pipeline loads a new period) through the AnalyticsStore port (theme 12).
  - Team alerts set by a manager for their people, filtered by each recipient's access.

### 5. Generated outputs: reports, decks, PDFs, images and infographics ✅ first increment shipped
- **What:** "Turn this into a 5-slide deck for my WBR", "Export this as a PDF report", "Make an
  infographic of Q3".
- **Shipped:**
  - A **Report Builder** agent writes a format-neutral document model from the conversation; an `outputs` MCP
    server checks it (sources by id, no invented numbers) and renders DOCX, PDF, Markdown, PPTX (native, editable
    charts and speaker notes), XLSX, CSV and PNG infographics. AI images through the gateway's image models.
  - Format know-how as on-demand **skills** (registry prompts), brand from the use-case profile (colours, font,
    logo, optional Office templates).
  - Files are stored in the object store, shown under the answer and kept in the library's **Created** tab.
- **Next:**
  - Edit and re-render: "make slide 3 a table", "same report as PDF" from the stored document model, without
    rewriting it.
  - Scheduled outputs: the weekly review deck rebuilt from fresh data (with theme 3 / 4's scheduler) and sent by
    email or Teams.
  - Share a file under the recipient's access (theme 28) and save files to the client's drive (theme 11).
  - Signed, expiring links to files (theme 36), for emails, alerts and chat tools.
  - Number-grounding for computed figures (theme 21), so totals and differences can be stated, not only copied.

### 6. Dashboards
- **What:** pin any answer, chart or KPI card to a personal dashboard that refreshes on open. A quick
  glance when the user comes back.
- **How:**
  - A pinned item stores its *recipe*, meaning the governed query or verified SQL plus its chart spec,
    not a snapshot.
  - Each refresh re-runs under the viewer's current entitlements (row-level security still applies).
  - Layouts in `app.dashboards`. Optional sharing within a team, plus a "what changed since your last
    visit" strip fed by automated insights.

### 7. User settings & personalisation ✅ first increment shipped
- **What:**
  - Appearance: theme, density, font family and size.
  - Answer style: concise vs. detailed, showing SQL, units and number format.
  - Voice: STT language, TTS voice and speed, auto read-aloud.
  - Default persona and store, notification channels, quiet hours.
- **Shipped:**
  - A **Settings** panel (sidebar ⚙) with Appearance (theme, density, font, text size), Answers (length, number
    format, default focus, custom instructions, show the queries), Voice (dictation language, read-aloud voice and
    speed, auto read-aloud, live-voice voice) and Start-up (default profile). Changes apply at once and save
    automatically.
  - `app.user_preferences` extended (migration 016): personal settings on the account, so they follow a person into
    every profile; the default focus on the workspace, because each role has its own data scope.
  - Settings reach the **prompts** (`{{user_preferences}}` in the session context), the **voice calls** and the **UI**.
    The default focus is applied in code to questions that name no part of the user's scope, so it holds with small models too.
  - Settings that change an answer's text are part of the **answer-cache key**; users on the defaults still share one
    cache.
- **Next:**
  - Notification channels and quiet hours, with alerts and scheduled insights (themes 3 and 4).
  - Units (e.g. margin in basis points or percentage points) and a preferred time grain (weekly or monthly views).
  - A preferred model per user once model routing exists (theme 25; `preferred_model` is already in the table).
  - Organisation defaults set by admins (e.g. compact numbers for a whole persona) that users can override.

### 8. Memory layer
- **What:** the assistant remembers what matters, within a chat and across chats. Four kinds of memory,
  each answering a different question. All of them come down to choosing what goes into the context window
  on a turn; they differ in how they are written, retrieved and expired.

  | Memory | Answers | Example | Today |
  |---|---|---|---|
  | **Short-term / working** | What are we doing right now? | "those two weeks" in a follow-up | ✅ Redis window of the last 5 messages with their sources (rows, excerpts), citable again; the within-turn LangGraph state |
  | **Episodic** | What happened before? | "On Nov 12 you reviewed S104 shrink, traced it to high-theft SKUs and planned locked fixtures" | ❌ the raw material is stored (messages, tool calls, feedback, traces) but nothing is recalled across chats |
  | **Semantic** | What do I know to be true? | "prefers weekly views", "focuses on footwear", "'comp' = comparable-store sales" | Organisational facts are curated (KPI catalog, `domain_notes`, SOPs). User facts: `app.user_preferences` exists but is not read into prompts yet |
  | **Procedural** | How do I do this well? | "aggregate SKU-week to store-week before joining plan"; "my WBR prep: sales vs plan, then OOS by category, then labor" | Hand-written only: prompts, `root_cause_method`, persona guidance, governed KPI SQL |

- **How:**
  - **Short-term:** keep the window and add a rolling summary of everything older than it, refreshed every
    few turns, so long chats keep their thread.
  - **Episodic:** when a conversation goes idle, a memory job distils it into a few episodes: topic,
    entities (stores, KPIs, SOPs), what was found, what was decided, and a pointer to the message and trace.
    Episodes are embedded (pgvector) and retrieved by relevance plus entity match at the start of a turn.
    An episode stores the *recipe* (KPI code or SQL), not the figures. On recall the numbers are fetched
    again, or labelled with the date they were true.
  - **Semantic:** wire `app.user_preferences` into the session context first. Then add facts that users
    state ("remember that ...") and facts the memory job proposes, which the user confirms.
  - **Procedural:** organisation-level procedures are learned from what worked and what failed, and go
    live only after admin approval. Examples: verified queries (theme 9), and recurring SQL errors and
    their fixes in `app.tool_calls` proposed as new domain notes. User-level procedures are saved routines
    ("prep my WBR") the user can run again.
  - **Reaching the prompts:** memories reach the prompts as variables (e.g. `{{user_memory}}`,
    `{{relevant_episodes}}`), so the prompts stay generic.
- **Scope: who a memory belongs to:**

  | Level | Holds | Why |
  |---|---|---|
  | **Workspace** (`<account>~<profile>`) | Episodes; role-specific facts ("watching S101 footwear") | Episodes contain data from one role's stores. Chats, files, RLS and the audit already key on the workspace |
  | **Account** | Personal facts with no data in them (answer style, vocabulary) | Safe to share across a person's roles |
  | **Tenant** | Procedural memory | Changes how everyone's answers are produced, so it is approved like a prompt version |

  Episodes shared across a team are left out for now: they need entitlement filtering on every read, and
  shared business events belong in annotations (theme 24) or automated insights (theme 3).
- **Rules:**
  - Memory never widens data access. Each episode records the store ids it touches, which are checked
    against the user's current access on every recall.
  - Memory is context, never evidence. It is not a citation source, and numbers still come from agents.
  - Every memory has provenance (message, trace), an optional expiry, and is shown in a "what I remember"
    screen where the user can edit or delete it.
  - Memories are not distilled from uploaded-file text without checks, so a document can't plant a
    lasting instruction (prompt injection).
  - Memories follow the same retention and deletion rules as chats and uploads.
- **Order:** explicit semantic memory (preferences, "remember this"), then episodic recall, then
  procedural learning (with theme 9), then the rolling summary.

### 9. Verified queries (known-good SQL) ✅ shipped
- **What:** stop regenerating SQL for questions that have already been answered well.
- **Status:** shipped as described below; see the README, *Verified queries*. Next steps:
  - Add the verified hit rate to the eval (`make eval`), per question.
  - Alert when a verified query's answers collect 👎, or when its SQL starts failing after a schema change.
  - Let the semantic layer (theme 10) compile verified queries from metrics and dimensions, rather than storing SQL.
- **How:**
  - Generated SQL behind 👍 answers, or flagged by admins, becomes a *candidate*. The admin screen
    gets a review queue to approve, parameterise (store, period) and name each one.
  - Approved queries are stored with an embedding of the questions they answer. The Data Analyst
    searches verified queries before writing new SQL.
  - Benefits: faster, cheaper and consistent answers, with a visible "verified" badge on the answer.
  - Evaluation: track the verified hit-rate and how often verified answers get 👎.

### 10. Semantic layer
- **What:** a governed model of metrics, dimensions, entities and synonyms ("comp", "foot traffic" →
  `fact_store_daily.foot_traffic`, "last month" → the fiscal month), so questions map onto the
  right SQL reliably.
- **How:**
  - Grow `app.kpi_definitions` and the KPI catalog into a full semantic model: metrics with
    dimensions and grains, join paths, and a fiscal-calendar dimension.
  - The agent selects metrics and dimensions, and a compiler writes the SQL. Free SQL remains the
    fallback, behind the existing guard.
  - Can adopt an open standard (e.g. dbt MetricFlow / OSI-style definitions) through an adapter, so
    clients can bring their existing models.
- **Why it matters:** this is the biggest lever on accuracy (it fixes errors such as joins at the
  wrong grain) and it underpins themes 2, 6, 9 and 13.

### 11. External connectors & actions
- **What:**
  - Bring context in from, and take actions in, the client's systems: CRM (create a follow-up task,
    log a store visit), calendar (schedule the DM visit the SOP requires), and documents (Google
    Drive, SharePoint, OneDrive) as knowledge sources.
  - Ticketing and communication tools (Teams, Slack, email).
- **How:**
  - Each system is an **MCP server**: an existing vendor server or our own. They are registered per
    tenant, with OAuth per user, so actions run *as the user*.
  - **Actions need confirmation:** the agent proposes, and the user approves in the UI before
    anything is written. Every action is audited like `app.tool_calls`.
  - Document connectors feed the same retrieval pipeline as uploads, while respecting the source
    system's permissions.

### 12. Platform-agnostic architecture (ports & adapters)
- **What:** restructure the backend into a **hexagonal architecture**. The domain (chat turns,
  KPIs, citations, insights, alerts) depends only on *ports* (interfaces). Technology lives in
  swappable *adapters*.
- **Ports to define:**

  | Port | Adapters today | Alternatives |
  |---|---|---|
  | `LLMProvider` / `Embeddings` | OpenAI-compatible gateway | Azure OpenAI, Bedrock, Vertex, Anthropic, self-hosted |
  | `AgentRuntime` (orchestration) | LangGraph | OpenAI Agents SDK, Semantic Kernel, CrewAI, a plain loop |
  | `AnalyticsStore` | Postgres + RLS, DuckDB | Snowflake, BigQuery, Databricks, Synapse, Redshift |
  | `VectorIndex` | pgvector | OpenSearch, Azure AI Search, Pinecone, Qdrant |
  | `ObjectStore` (incl. signed links, theme 36) | S3 API (RustFS) | AWS S3, Azure Blob, GCS, MinIO |
  | `Cache` / `Lock` | Redis | Memorystore, ElastiCache, in-process |
  | `Tracing` | MLflow | Langfuse, Phoenix, OpenTelemetry backends |
  | `IdentityProvider` | dev header | OIDC: Entra ID, Okta, Auth0, Google |
  | `WebSearch` / `ExternalData` | (new, theme 37) | Search APIs or the model provider's built-in search; statistics, weather, news and market-data APIs |
  | `Scheduler` / `Notifier` | (new) | Cron, Celery, cloud schedulers; email, Teams, Slack |

- **How:**
  - Introduce the ports incrementally, starting with LLM, analytics store and identity.
  - Keep MCP and A2A as the external contracts, since they are already vendor-neutral.
  - Configuration selects the adapters.
  - Ship container images with Helm/Terraform modules for each major cloud, plus a single-node
    "appliance" deployment for pilots (theme 39).

### 13. Trust: security, privacy, compliance & explainability
- **Authentication:** OIDC/SAML SSO replaces the dev `X-User` header. Service-to-service auth moves to
  short-lived signed tokens (mTLS or workload identity).
- **Authorisation:** role- and attribute-based access shared by chat, dashboards, insights,
  connectors and admin. Entitlements are synced from the client's HR/IAM.
- **PII:**
  - Detection and redaction for prompts, tool results, traces and logs.
  - Data-minimisation policies per tenant.
  - Retention and deletion of chats, uploads and memories.
- **Security:** prompt-injection defences for documents and connectors (run as guardrails, theme 35), rate
  limiting, secrets in a vault, tenant isolation (schema or database per tenant), dependency and container
  scanning, and signed, expiring links for every file handed to a user (theme 36).
- **Compliance:** audit trails (largely in place), data residency options, and SOC 2 / ISO 27001-ready
  controls and evidence.
- **Explainability for users:**
  - A "how I got this" view for each answer: agents used, the driver path, SQL in plain English,
    sources and confidence.
  - Clear separation of fact and recommendation.

### 14. Pilot readiness
- **Demo:** the fictional Cascade Ridge Outfitters tenant, a scripted demo path per persona, and a
  showcase of the admin and trace screens. All resettable with one command.
- **Onboarding a new client:**
  - A repeatable tenant setup: map their data to the semantic layer, load their KPIs, SOPs and driver
    tree, and connect their identity provider.
  - Accelerated by schema discovery and BI KPI extraction (themes 15-17).
  - A runbook and checklist for this.
- **Evaluation:**
  - Grow the evaluation set (`eval/`) into an automated quality gate per tenant: accuracy against
    known answers, groundedness, citation coverage and latency.
  - Results are visible to the client in admin.
- **Documentation:** an architecture overview, a security whitepaper, an admin guide and a user quick
  start.

---

## Client ecosystem & enterprise context

These themes make the core solution quick to implement in a new client's environment, and grow it from a
retail analytics copilot into an enterprise decision-intelligence platform.

### 15. Deployment models & client onboarding accelerators
- **What:** one core, deployable two ways. A choice per client, not a fork of the code.
  - **Hosted (SaaS):** multi-tenant, with tenant isolation.
  - **In the client's environment:** their cloud subscription or on-premises, run by us or by them.
- **How:**
  - Ports & adapters (theme 12) make the infrastructure swappable.
  - Infrastructure-as-code modules for each cloud (theme 39), and configuration-driven tenants. A tenant's
    personas, KPIs, SOPs, driver tree and connectors are configuration, not code.
  - **Onboarding accelerators:** a guided setup that discovers the client's sources, proposes
    mappings and generates the tenant configuration for review. The target is weeks, not months.
  - Versioned releases and upgrade paths, so in-client deployments can take new versions safely.

### 16. Any data layer, including medallion lakehouses
- **What:** work with whatever data architecture the client has: a medallion lakehouse
  (bronze/silver/gold on Databricks, Microsoft Fabric, Snowflake, BigQuery), a classic warehouse, or
  operational databases.
- **How:**
  - `AnalyticsStore` adapters (theme 12) for each platform, pushing queries down to the client's
    compute. Entitlements are enforced natively where the platform supports it (Unity Catalog, Fabric /
    Snowflake row access policies); otherwise in our query layer.
  - **Schema discovery and profiling:** read catalogs (Unity Catalog, Purview, information_schema),
    profile tables, and detect layers, grains and keys. Then *propose* the semantic-layer mapping
    (theme 10) for a human to approve. Prefer curated gold or silver tables over raw bronze.
  - Lineage from each answer back to the client's tables, so their data team can trust and debug it.

### 17. Extract KPIs from existing BI tools
- **What:** many clients' KPI logic lives only inside their reports (Power BI, Tableau, MicroStrategy,
  SSRS / paginated reports), not in any file. Extract it so the copilot uses the *same* definitions
  people already see.
- **How:**
  - **Extractors per tool**, authenticated with the client's service principal or service account:
    - Power BI: the scanner / admin and XMLA APIs, giving measures (DAX), tables, relationships and
      roles.
    - Tableau: the Metadata API, giving calculated fields, data sources and lineage.
    - MicroStrategy and SSRS: their metadata and report definition APIs.
  - **Translate** measures and calculated fields into the semantic layer (theme 10) with LLM
    assistance, keeping the original expression and a link to the source report.
  - **Validate:** the translated KPI's result is checked against the report's own numbers.
  - **Approve:** admins review the mapping before it goes live (same workflow as verified queries,
    theme 9).
  - Re-sync on a schedule, flagging definitions that changed upstream.

### 18. Embedded BI: one place to work
- **What:** embed the client's existing reports and dashboards inside the copilot instead of asking
  users to switch tools. Users can ask about a report they're looking at, and answers can sit next to
  the report tiles.
- **How:**
  - `EmbeddedBI` adapters: Power BI Embedded (embed tokens that carry the user's row-level security),
    Tableau Embedding API (connected apps), and similar for other tools.
  - Embedded reports can be added to copilot dashboards (theme 6) alongside pinned answers.
  - "Ask about this report": the report's filters and visible KPIs are passed to the chat as context,
    resolved through the extracted semantic model (theme 17), so numbers match what's on screen.

### 19. Enterprise context engine
- **What:** a unified, permission-aware context layer over all the sources an organisation runs on,
  feeding every agent:
  - Structured: warehouse, lakehouse, operational systems.
  - Semi-structured: JSON, logs, events, APIs.
  - Unstructured: SOPs, documents, SharePoint/Drive, email.
  - External: news and RSS feeds, market and weather data (first through web search, curated sources and
    source APIs, theme 37).
- **How:**
  - **Ingestion connectors** (batch and streaming), with freshness tracking, built on the same pipeline
    as uploads (extract, chunk, embed, index).
  - **Entity resolution and a knowledge graph** linking stores, products, vendors, people and
    events across sources. For example, a vendor email about a delay links to that vendor's SKUs and
    the stores out of stock.
  - **Permission-aware retrieval:** source-system permissions are preserved and enforced at query time.
  - **Signals:** external and unstructured events become inputs to automated insights (theme 3) and
    diagnostics (theme 2). For example, "conversion dipped *and* a storm was in the news that weekend".

### 20. Decision intelligence
- **What:** the end goal, which ties the themes together. For a decision the user faces:
  1. Diagnose the situation (theme 2), drawing on the full context (theme 19).
  2. Propose options and simulate their impact (theme 1), checked against the organisation's standards
     (SOPs).
  3. Recommend one, with evidence and confidence.
  4. Carry it out through connectors (theme 11), with the user's approval.
  5. Track the outcome afterwards, to learn which recommendations worked.
- **How:** a decision record (situation, options, chosen action, expected and actual impact) that is
  auditable, explainable, and used to improve future recommendations and evaluation.

---

## Quality, workflow and platform

These themes make answers more accurate, cheaper and easier to act on, and they build directly on the
current code.

**Answer quality & trust**

### 21. Number-grounding verifier
- **What:** a deterministic check, with no LLM, that every number in an answer matches the source it cites.
- **How:**
  - After the answer is written, find each number next to a `[D#]` / `[U#]` and check it against that
    source's rows, or against a value derivable from them (difference, ratio, share, total).
  - On a mismatch: regenerate once with the error as feedback; if it still fails, flag the number in the
    UI ("check this").
  - Record the verdict on the trace and in the eval, as a groundedness metric for numbers.
- **Why:** eval run smoke-2 scored grounding 1.0 but correctness 0.8, and analytics accuracy 49.7. Answers
  cite sources, but the numbers in them don't always match. Rows are already kept on every citation.

### 22. Clarify before running
- **What:** when a question is ambiguous ("last month", "my best store", "margin"), the orchestrator asks
  one short question with clickable options instead of guessing.
- **How:** a `clarify` tool for the orchestrator that ends the turn with options. The options are rendered
  as chips, like "Ask next". Ambiguity rules (periods, metric names) come from the use-case profile.
- **Why:** wrong period or metric shows up as `missing_fact` failures, and each wasted turn costs credits.

### 23. Data-health awareness
- **What:** the agent knows when the data itself is unusual (gaps, partial weeks, zero-traffic days,
  outliers) and says so instead of reading it as performance.
- **How:** a `data_health` tool in `tenant-data` that profiles the rows behind a result. The Data Analyst
  calls it when a value fails a sanity check. For example, S103's zero-traffic day on 2026-09-22 is
  explained as a power outage, not reported as a conversion collapse.

### 24. Event annotations
- **What:** managers tag dates and stores with what happened ("power outage", "atmospheric-river weekend",
  "Fall Gear Up promo"). The data shows *what* happened; annotations say *why*.
- **How:**
  - Table `app.annotations` (store or district, date range, text, author).
  - Added from the chat ("note that...") or from a chart point.
  - Filtered by store entitlements, so it is shared context, not private memory.
  - The Data Analyst receives the annotations that overlap the period of a "why" question. They feed
    diagnostics (theme 2) and insights (theme 3).

**Cost & speed**

### 25. Model routing
- **What:** use the cheapest model that answers each question well.
- **How:**
  - A small classifier per turn sends lookups to a small model and root-cause and multi-agent analysis to
    a stronger one (`gpt-4.1` gave noticeably better root-cause analysis in testing).
  - The routing table is configuration. The chosen model is recorded on the message and the trace.
  - The eval measures accuracy and cost per route.

### 26. Semantic answer cache ✅ shipped
- **What:** reuse a recent answer when the same question is asked again in the same scope.
- **Status:** shipped for a chat's first question; see the README, *Answer cache*. Next steps:
  - Cache follow-ups too, keyed on the self-contained request the orchestrator writes for the agents.
  - Track the hit rate and 👎 on cached answers in the eval and admin trends.
  - An explicit data version from the client's pipeline (load id, lakehouse snapshot) instead of Postgres
    statistics, through the `AnalyticsStore` port (theme 12).
- **How:**
  - Cache key: question embedding, store scope, data version and prompt versions.
  - A hit returns the saved answer, sources and charts, marked "from earlier today", with a refresh button.
  - Invalidated when the data or a prompt version changes.
- **Why:** store managers ask the same few questions every week, and the data doesn't change in between.

**Closing the loop**

### 27. Action register with impact tracking
- **What:** "Recommended actions" in an answer become tracked items, and the copilot later measures
  whether they worked.
- **How:**
  - One click turns an action into an item: owner, due date, the SOP clause behind it, and **the KPI and
    target to watch**.
  - Table `app.actions`, listed on the welcome screen and in the WBR. SOP deadlines ("escalate within 48h")
    are tracked as compliance.
  - After the due date the copilot runs the governed KPI before and after, and reports the outcome: "Locked
    fixtures at S104 from wk 36; shrink 3.4% → 2.6% [D1]".
  - Outcomes feed episodic memory (theme 8) and are the first concrete step towards decision records
    (theme 20).

### 28. Share a thread under the recipient's access
- **What:** a user shares an analysis, e.g. a District Manager sends the S104 thread to that store's
  manager.
- **How:** sharing stores the recipe (governed queries, verified SQL, chart specs), not the rows. The
  recipient's view re-runs the recipe under *their* row-level security, as dashboards do (theme 6).
  Shares are audited. Built around the DM ↔ SM weekly review cadence.

### 29. Drill-down from data cards
- **What:** clicking a bar, point or cell asks "why did this move?" with that store, week and KPI
  already filled in.
- **How:** the chart passes the selected datum and its source id to the composer as a structured
  follow-up. The orchestrator resolves it against the earlier sources it already keeps.

**Field use & people**

### 30. Hands-free "floor mode" ✅ first increment shipped
- **What:** a continuous voice conversation for a manager walking the selling floor.
- **Shipped:** voice mode for the chat (speech in and out over the gateway's realtime API, relayed by the API):
  what the user says is posted as their chat message, the answer streams into the chat as usual and is read
  aloud sentence by sentence as it streams, with server voice activity detection and interruption.
- **Next:** a mobile-first full-screen mode with large controls, push-to-talk for noisy floors, wake-word, and
  reading out alerts (theme 4) as they arrive.

### 31. Coaching mode for new managers
- **What:** teaches KPIs and SOPs with the user's own store data, and runs short scenario drills ("OOS hit
  8% in footwear: what does SOP-SM-001 require?").
- **How:** a persona-aware mode that uses the SOP Advisor and Data Analyst. Progress is kept per
  workspace. Content comes from the SOPs and the KPI catalog, so it stays generic.
- **Why:** high turnover (S104 is above 130%, including a Department Lead) means managers new to the role
  are common.

**Platform & governance**

### 32. Prompt release gate
- **What:** a prompt version can only reach `@production` if it passes the eval.
- **How:**
  - Saving a new version in the MLflow UI triggers the regression suite against the current
    `@production`.
  - Accuracy, cost and latency are compared, and the alias move is blocked on a regression.
  - An optional canary serves the new version to a share of turns first.
  - 👎-rated traces are proposed as new eval cases after review, so the suite grows from real use.
- **Why:** business users can edit prompts today without a safety net. The registry, `make eval` and
  feedback linked to traces already exist.

### 33. The copilot as an MCP / A2A server
- **What:** expose the copilot itself as a tool other assistants and channels can call: Teams, Slack,
  other copilots.
- **How:** an MCP server and an A2A agent card in front of the chat service, with the caller's identity
  mapped to a workspace. Entitlements, credits and audit apply as in the app. Connectors (theme 11) bring
  context in; this takes the copilot out to where users already work.

### 34. Register specialist agents without code
- **What:** an admin adds a new specialist (e.g. pricing, workforce planning) by registering its A2A agent
  card, and the orchestrator starts using it.
- **How:** an agent registry in the admin screen (URL, card, which personas may use it, a health check).
  The orchestrator's `AgentDirectory` already discovers agents from their cards. Calls are traced and
  audited like the built-in agents.
  The model registry (theme 1) is the same pattern for predictive models: registered endpoint, persona grants,
  health check, enable/disable.

**Safety**

### 35. Guardrails
- **What:** one guardrail layer that checks what goes into and comes out of every model and agent call. It
  is configured per use case and visible in admin. It brings together the checks that exist today (SQL guard,
  chart and output checks, model contracts) and the ones planned in other themes (PII in 13, prompt injection
  in 8 and 13, numbers in 21). Each check runs at a known point, records what it found, and can be tuned
  without code.
- **Where checks run:**

  | Point | Checks |
  |---|---|
  | **Input** (typed messages, voice transcripts) | Jailbreak and instruction-override attempts, harmful or abusive content, PII (theme 13), topics outside the use case |
  | **Retrieved content** (SOPs, uploads, connector documents, tool results) | Instructions hidden in content (indirect prompt injection): content is passed to the model as data, tagged with its source, never as instructions. PII |
  | **Tool calls** | Which tools each persona and agent may call; argument checks (SQL guard, model contracts, scope inputs); budgets per turn for calls, rows, time and credits; actions that write anything need the user's approval (theme 11) |
  | **Output** (answers, charts, generated files, read-aloud) | Claims supported by the cited sources (numbers in theme 21, statements here); no data outside the user's access; harmful content; PII; fact kept apart from recommendation; no leaking of system prompts or internal ids |

- **How:**
  - A `Guardrail` port (theme 12) with swappable adapters: built-in deterministic checks (rules, patterns,
    the existing SQL guard), a small classifier model, an LLM judge, or an external guardrail service.
    Configuration picks the adapter for each check; no vendor SDK in core logic.
  - A guardrail policy per use case in `usecase.yaml`: topics in scope, refusal wording, sensitive terms, PII
    types and thresholds, with overrides per persona. No domain words in code.
  - Each check returns one verdict: pass, warn, redact, block, or ask (hands over to "Clarify before
    running", theme 22). A block gets a short, polite refusal that says what the copilot can help with
    instead. A warning shows as a note on the answer.
  - Cheap checks run inline. Slower ones (an LLM judge) run alongside the turn or after streaming, and
    flag the answer rather than hold it back, where the policy allows.
  - Data access and actions fail closed. Quality checks fail open with a warning. Both are configurable.
  - Every verdict is a span on the turn's MLflow trace and a row in an audit table, so admins can see which
    check fired, on what, and why.
- **Admin:** a Guardrails tab to turn checks on or off per use case and persona, set thresholds, test a
  message against the policy, review blocked and flagged turns, and mark false positives. Marked false positives
  are proposed as eval cases.
- **Eval:** a red-team set in `eval/` (jailbreaks, documents with injected instructions, out-of-scope questions,
  requests for data outside the user's access, PII) run by `make eval`. The block rate and false-positive rate
  are tracked per campaign and are part of the prompt release gate (theme 32).
- **Why:** checks exist today, but they are spread across services and cover only SQL, charts, generated files
  and model inputs. User messages, retrieved text and the wording of answers are not screened, and there is no
  single place to see or tune what was blocked. Memory (8), actions (11) and other assistants calling the
  copilot (33) each widen what can go wrong, so guardrails should be in place before them.
- **Order:** input screening and out-of-scope refusal, with trace spans and the audit table; then injection
  checks on retrieved content and per-turn tool budgets; then claim checks on answers and the admin tab. The
  red-team set grows with each step.

### 36. Signed, expiring links for files (shared access signatures)
- **What:** every file the copilot gives a user (generated documents, decks, spreadsheets, CSV exports,
  chart images, infographics, AI images, and their own uploads) is reached through a **signed link**: a
  URL that opens one file, read-only, until it expires. Examples are an Azure Blob SAS, an S3 presigned URL
  or a GCS signed URL. The link can go into an email, an alert or a chat message in Teams or Slack. It still
  works where there is no session cookie, and the file never has to be made public.
- **Today:** generated files and uploads are streamed through the API on the user's session cookie
  (`/api/outputs/{id}/content`, `/api/uploads/{id}/content`). Chart images and table CSVs are built in the
  browser. That works inside the app but not for links that leave it.
- **How:**
  - A `signed_url(key, expires, filename, content_type)` method on the `ObjectStore` port (theme 12), with an
    adapter for each store: S3 API presigned URLs (RustFS, AWS S3, MinIO), Azure Blob SAS (a user-delegation
    SAS, signed with an Entra ID key rather than the account key), and GCS V4 signed URLs.
  - **Proxy mode:** when the object store can't be reached from the user's network (private endpoints, local
    development, a fixed share host), the API issues its own signed token instead. It checks the token and
    streams the file, so the link looks and behaves the same.
  - The access check happens when the link is issued: the API signs a link only for a file the person may
    open. Files hold data produced under that person's access, so links are short-lived by default. Sending
    an analysis to someone else uses "Share a thread under the recipient's access" (theme 28), not a signed
    link to the sender's file.
  - Every link is scoped: one object, read-only (GET only), with its file name and content type fixed so it
    downloads as intended, and HTTPS only. Optional limits: the client's IP ranges, and one-time use (proxy
    mode).
  - Expiry is set by policy: minutes for in-app downloads, longer (capped by the admin) for links in emails,
    alerts and scheduled outputs (themes 4 and 5). A link to a file the user has deleted stops working.
  - **Revocation:** an admin can revoke the links for a file, a user or a workspace. Depending on the store,
    this revokes the delegation key, rotates the signing key, or adds the token to a deny list (proxy mode).
  - **Audit:** each issued link is recorded (file, who, when it expires, why it was issued), and downloads
    are recorded too where the store's access logs or proxy mode allow. Both show up in the admin screen's
    audit. Links are never written to traces or logs in full: the signature is redacted.
  - **Admin settings:** whether links may leave the app at all, the maximum expiry, and whether links in
    emails require sign-in first. Settings apply per workspace.
  - Chart images and table CSVs get "Copy link" by first being saved as a generated file, which then gets a
    signed link like any other file.
- **Why:** alerts, scheduled outputs, connectors and the copilot as an MCP / A2A server (themes 4, 5, 11
  and 33) all hand files to people outside the app session. Signed links do that without public buckets or
  long-lived URLs. Large files can also be served straight from the object store instead of passing
  through the API.

**External context**

### 37. Web search, curated sources and external data APIs
- **What:** answers that bring in the world outside the organisation, such as current market conditions,
  macroeconomic factors (inflation, interest rates, employment, consumer confidence, fuel and commodity
  prices), weather, and industry and competitor news. These are set next to the organisation's own numbers:
  "is our dip in line with the market?", "how is consumer confidence trending in our regions?", "what
  changed in the market last month?".
- **Three kinds of source**, chosen by the admin per workspace and persona:

  | Mode | What it uses | Best for |
  |---|---|---|
  | **Open web search** | A search provider, with the top pages fetched and read | Recent news, open questions |
  | **Curated sources only** | Sources an admin has approved as credible (sites, publications, RSS feeds, specific pages). Search is restricted to them, or runs over an index built by crawling them on a schedule | Trusted context with known provenance; answers use only these sources |
  | **Source APIs** | Structured data from the sources' own APIs: statistics offices, central banks, weather services, news APIs, licensed market-data providers | Exact numbers as time series, joinable to internal KPIs |

  A workspace setting picks the policy: off, curated only, curated first then open web, or open web. In
  "curated only", if nothing relevant is found, the answer says so rather than falling back to the open web.
- **How:**
  - A **Market Analyst** specialist agent (A2A), offered to the orchestrator only when the workspace has
    external sources enabled. It runs alongside the Data Analyst, so one answer can compare internal and
    external figures.
  - **Ports** (theme 12): `WebSearch` with swappable adapters (search APIs, or the model provider's built-in
    search), and `ExternalData` for source APIs. No vendor SDK in core logic.
  - An **`external_data` MCP server**: search the approved sources, read a page, list the series a source
    API offers, and fetch a series for a period and region.
  - **Source registry** in admin, the same pattern as the model registry (theme 1). For each source: the
    endpoint or site, authentication (keys kept in the vault), the series or topics it covers, a trust tier,
    refresh schedule, licence terms, the personas allowed, a health check, a test run, and on/off. Which
    indicators matter, and the regions they map to, come from the use-case profile, not code.
  - **API data is stored as dated snapshots** (value, period, region, source, retrieved-at). It can then be
    charted next to internal KPIs, used as inputs to forecasts and what-if models (theme 1), shown as external
    context in driver-tree walks (theme 2), and watched by automated insights and alerts (themes 3 and 4).
  - **Citations:** web pages as `[W#]` (publisher, title, URL, published date) and API series as `[E#]`
    (source, series, period, retrieved-at). External facts are always labelled as external, show how fresh
    they are, and are never presented as the organisation's data. Numbers from source APIs go through
    number-grounding (theme 21).
- **Trust and privacy:**
  - **Nothing internal leaves in a query.** Outbound searches are rewritten to drop internal names, figures,
    personal data and other confidential terms before they go to a provider. Every outbound query is
    audited.
  - **Web content is untrusted input:** it passes through guardrail checks on retrieved content, including
    prompt-injection checks (theme 35), and is given to the model as data.
  - **Credibility:** the answer names each source and its trust tier, and says so when sources disagree.
    Admins can block domains.
  - **Terms:** robots rules and API terms are respected, and only what a licence allows is stored.
- **Cost:** search and API calls are charged to the credits ledger. Results are cached with a time limit set
  per source, so a popular series is fetched once, not once per question.
- **Why:** internal data shows what happened in the business, but not whether it was the business or the
  market. Today the copilot only knows the organisation's data, its SOPs and the user's uploads. This is also
  the first step of the "External" part of the enterprise context engine (theme 19).
- **Order:** source APIs for a few key indicators first (structured, most credible, easy to verify), with the
  registry, the MCP server and `[E#]` citations. Then curated web sources (restricted search and scheduled
  crawling) with `[W#]` citations. Then open web search behind the admin switch. Then external drivers in
  diagnostics and insights.

### 38. Live data: incremental loads, change data capture and freshness
- **What:** in a real deployment, data arrives continuously: hourly, daily, weekly or monthly feeds, late
  rows, corrections to past periods, new stores and products, people changing roles. The copilot takes each
  change in without a reload or downtime, always answers on the latest published data, says how fresh it is,
  and reacts to new data (cache, alerts, insights) as it lands.
- **Where we are today:** the synthetic tenant is one fixed quarter, loaded once. Some pieces already suit
  live data; others assume the snapshot.

  | Ready for live data | Assumes a one-off snapshot |
  |---|---|
  | Facts have clear grains and natural keys (store x day, store x SKU x week), so rows can be upserted | The tenant loader drops and recreates the whole schema, then bulk-loads every CSV: a full reload that takes the data away while it runs |
  | Governed KPIs take a date range (`:start_date`, `:end_date`), not fixed weeks | Weekly keys leave out the year (`store_id, sku, fiscal_week`), so a second year collides with the first; driver trees and `run_kpi_by_week` also key on the week alone |
  | Row-level security filters every new row by store with no extra work | The period is fixed in several places: `data_period` and `calendar_notes` in `usecase.yaml` ("this quarter" means FY2026 Q3), `DATA_PERIOD` and the default weeks 27-39 in `tenant_data`, and the alert scheduler's loaded-periods range |
  | The answer cache already fingerprints writes to the tenant tables, so a load never serves a stale cached answer | That fingerprint is global: any write invalidates every cached answer, so hourly loads would leave the cache almost always empty |
  | The loader's reconciliation checks (sales identities, inventory roll-forward, plan coverage) are a first set of data-quality gates | No load metadata: no batch id, load time or source timestamp on rows, no watermark per table, nothing to say "data through 7 Dec" |
  | SOP documents carry a content hash | The SOP reload truncates and re-embeds every document, changed or not |
  | The alert scheduler (theme 4) has "latest complete period" windows and event de-duplication | Dimensions are overwritten in place: an employee's transfer moves their history to the new store (turnover reads the current `store_id`), and a new store needs its access rows added by hand |
  | | The eval set's exact outputs only hold for the frozen data |

- **Design:**
  - **The copilot reads a curated layer; it does not replace the client's pipeline.** Where the client
    has a lakehouse or warehouse (theme 16), the copilot queries it in place and reads its change features
    (Delta Change Data Feed, Snowflake streams, Fabric mirroring) only for watermarks and events. Where the
    copilot hosts the data (Postgres today), a small ingestion service owns the loads below.
  - **Three layers:** *landing* (each batch kept as delivered, append-only Parquet in the object store,
    so any load can be replayed or audited), *curated* (the `tenant` schema, upserted by natural key) and
    *serving* (store x week summaries for KPIs, refreshed incrementally for the periods a batch touched).
  - **A load mode per table, declared in the use-case pack**, never in platform code: `snapshot` (small
    reference tables), `append` (immutable events), `upsert` by key (facts that get restated), `cdc`
    (rows with an insert / update / delete operation from a change feed), plus how deletes are handled
    (soft delete by default) and the expected arrival schedule.
  - **Batch contract and load ledger:** every batch has an id, source, extracted-at time, row count and
    checksum. A ledger table records status, rows inserted / updated / deleted, the periods touched,
    quality results and the new watermark per table. Loads are idempotent: replaying a batch changes
    nothing.
  - **Schema changes:**
    - Period keys include the year (or use the date) in primary keys, indexes, driver-tree `week`
      expressions and the weekly tools.
    - Audit columns on curated tables: batch id, loaded-at and source updated-at.
    - History kept (SCD type 2: valid from / to, current flag) for dimensions where it matters, chosen
      per table in the pack; facts carry the attribute at the time of the event where a KPI needs it (for
      example the store an hour was worked in).
    - Large facts partitioned by month for pruning and retention.
    - Tenant DDL becomes versioned, additive migrations like the app schema. The loader never drops the
      schema.
  - **Quality gates before publishing:** the reconciliation checks become declared checks in the pack
    (row counts, identities, continuity, referential integrity, plausible ranges, freshness). A batch that
    fails is quarantined and reported, not published. This feeds data-health awareness (theme 23).
  - **Atomic publication:** a batch is staged, checked and merged in one transaction, so a question never
    sees half a load. Publishing emits a `data.published` event (tables, periods and scope units touched).
  - **Downstream reacts to the event, not to a timer:**
    - *Answer cache:* a version per table instead of one global fingerprint; each cached answer records
      the tables (and periods) it read and is dropped only when those change.
    - *Alerts and automated insights (themes 3, 4):* rules whose KPI reads a changed table are checked
      right after publication, as well as on their cadence. The "latest complete period" comes from the
      calendar and the data watermark, not a fixed range.
    - *Conversations:* cited results record the watermark they were read at, so a follow-up after a load
      can say "the data has been updated since".
    - *Knowledge:* documents re-chunked and re-embedded only when their content hash changes; removed
      documents deleted.
    - *Predictive models (theme 1):* each estimate records the data watermark it used; the event tells
      model hosts new data is available for refresh or retraining.
  - **Relative time everywhere:** a platform calendar service built from the pack's fiscal calendar (date
    to fiscal year, quarter, month, week) plus "today" and the watermarks. It resolves "this week", "last
    quarter" and "month to date" in code, works out which periods are complete or partial, and fills the
    prompts' `{{data_period}}` from the data actually loaded (rebuilt on publication) instead of a fixed
    value in `usecase.yaml`. Verified queries, driver trees and alert windows take relative periods.
  - **Freshness for users and admins:** every data citation carries "data through"; partial periods are
    labelled ("week to date, 3 of 7 days"); an admin Data health tab shows loads, lag against each feed's
    expected schedule, failures and quarantined batches; a late feed raises an admin alert.
  - **Ports (theme 12):** a `ChangeFeed` / `DataIngestion` port with adapters for file drops (CSV or
    Parquet in the object store), Postgres logical replication or Debezium over Kafka, Delta Change Data
    Feed, Snowflake streams and Fabric mirroring. Scheduling reuses the `Scheduler` port from alerts.
  - **Testing with moving data:** a replay tool splits the synthetic data into batches and plays them in
    order, including late corrections and a dimension change. Tests assert upserts, quality gates, cache
    invalidation, alerts firing and freshness labels. The eval set runs against a pinned snapshot (an
    as-of date) so exact outputs stay valid, and the data generator can produce further periods.
- **Order:**
  1. Foundations, with no change in behaviour: year in period keys, audit columns, versioned tenant
     migrations instead of drop and recreate, the load ledger, an upsert loader for batch files, and the
     replay tool.
  2. Relative time: the calendar service, `{{data_period}}` computed from the data, and the fixed weeks
     removed from tools, trees and alerts.
  3. Freshness: "data through" on citations and answers, the admin Data health tab, late-feed alerts.
  4. Event-driven downstream: `data.published`, per-table cache versions, alerts and insights on
     publication, incremental knowledge embedding.
  5. Change feeds and history: CDC adapters, SCD type 2 dimensions, partitioning and retention.
- **Why:** a pilot runs on the client's real feeds from the first week. Without this, every new batch means
  a full reload with downtime, the second fiscal year breaks the weekly keys, "this quarter" keeps meaning
  the demo quarter, and users can't tell whether a number includes yesterday.

**Deployment & adoption**

### 39. Ready-made cloud infrastructure: Terraform modules for Azure, AWS and Google Cloud
- **What:** tested Terraform modules (also usable with OpenTofu) that set the copilot up in a client's Azure
  subscription, AWS account or Google Cloud project on the managed services it needs. One apply plus one
  bootstrap job takes an empty environment to a working app. The inputs and outputs are the same on all
  three clouds, so a new deployment is a short variables file, not a project. Pilots and production use the
  same modules with a different size profile.
- **What the app needs from each cloud** (today's local stack in brackets):

  | Need | Azure | AWS | Google Cloud |
  |---|---|---|---|
  | Containers: API, MCP servers, A2A agents, alert scheduler (`run_backend.py` processes) | Container Apps, one environment, only the API exposed; Container Apps jobs for one-off tasks | ECS on Fargate behind an Application Load Balancer, Service Connect between services; ECS tasks for one-off jobs | Cloud Run services, internal ingress except the API, the scheduler with one always-on instance; Cloud Run jobs |
  | Web app (Vite build), served with `/api` on one HTTPS origin for cookie sessions | Front Door + Storage static website (or Static Web Apps) | CloudFront + S3 | External HTTPS load balancer + Cloud Storage (Cloud CDN) |
  | Postgres 17 with pgvector, row-level security and the read-only agent role (Postgres container) | Azure Database for PostgreSQL flexible server (`vector` allow-listed) | RDS for PostgreSQL (or Aurora PostgreSQL) | Cloud SQL for PostgreSQL (or AlloyDB) |
  | Redis (Redis container) | Azure Managed Redis | ElastiCache (Valkey or Redis OSS) | Memorystore |
  | Object store for uploads, generated files and MLflow artifacts (RustFS, S3 API) | Blob Storage | S3 | Cloud Storage |
  | MLflow tracking and prompt registry (MLflow container) | MLflow on Container Apps, its database on the same Postgres server, artifacts in Blob Storage | The same on ECS, RDS and S3 | The same on Cloud Run, Cloud SQL and Cloud Storage |
  | Secrets: LLM key, database passwords, service token, SMTP, sign-in client secrets (`.env`) | Key Vault | Secrets Manager | Secret Manager |
  | Container images | Azure Container Registry | ECR | Artifact Registry |
  | Alert email (Mailpit) | Communication Services Email (SMTP) | SES (SMTP) | An SMTP relay (Google Workspace or a mail provider); Google Cloud has no email service of its own |
  | LLM and embeddings (the OpenAI-compatible gateway) | Azure OpenAI in AI Foundry, or the gateway | Bedrock, or the gateway | Vertex AI, or the gateway |
  | Sign-in (Google) | Entra ID (OIDC) | Cognito or the client's identity provider | Identity Platform or Google |
  | Network, TLS and DNS | VNet, private endpoints, managed certificates, DNS zone | VPC with private subnets, ACM certificates, Route 53 | VPC, private services access for Cloud SQL and Memorystore, Google-managed certificates, Cloud DNS |
  | Logs, metrics and alarms | Azure Monitor + Log Analytics | CloudWatch | Cloud Logging + Cloud Monitoring |

- **Where we are today:**
  - Everything runs on one machine: `docker compose` for the data services and `run_backend.py` for every
    app service as a local process. The app has no container images yet (only MLflow does).
  - Services find each other at `127.0.0.1:<port>`. Separate containers need a configurable address for each
    MCP server and agent.
  - The object store is reached through the S3 API. That suits AWS S3 and Cloud Storage (with HMAC keys), but
    Azure Blob Storage has no S3 API, so Azure needs the `ObjectStore` adapter from themes 12 and 36 first.
  - The loaders create the `vector` extension and the agent role as the admin user. Managed Postgres has no
    superuser, so they must work with the cloud's admin role (`azure_pg_admin`, `rds_superuser`,
    `cloudsqlsuperuser`).
  - Ready already: all configuration comes from environment variables (`.env.example`), and every service
    has a health endpoint.
- **Design:**
  - **Layout:** `infra/terraform/modules/<cloud>/<component>` (network, database, cache, storage, registry,
    secrets, services, edge, email, observability) and one root stack per cloud in
    `infra/terraform/stacks/<cloud>` that composes them. A deployment is a `.tfvars` file plus a remote state
    backend (an Azure Storage account, S3 with state locking, or a Cloud Storage bucket), created by a small
    bootstrap module.
  - **One interface on every cloud:**
    - The same variables: name prefix, region, size profile, domain, image tag, use-case pack, LLM provider
      and model, sign-in provider, alert email sender and network mode.
    - The same outputs: app URL, database host, bucket, secret names, and the app's settings as a generated
      environment block.
    - A test checks the generated settings against `.env.example`, so no cloud can miss a new app setting.
  - **Size profiles:**
    - `pilot`: the smallest sizes, one zone, one replica of each service, a burstable database.
    - `production`: a zone-redundant database with point-in-time restore, replicas and autoscaling for the
      API and agents, a web application firewall at the edge, private endpoints only.
    - `single-vm`: today's compose stack on one virtual machine, with managed Postgres or local volumes. The
      quickest way to run a demo inside a client's tenancy.
  - **Fit the client's landing zone:**
    - Every module can use an existing resource instead of creating one: the VNet / VPC and subnets, DNS
      zone, key vault, registry, Postgres server and log workspace.
    - Modules take the client's tags and naming, and work under their policies (Azure Policy, AWS service
      control policies, Google Cloud organisation policies).
    - Nothing needs owner rights over the whole subscription, account or project.
  - **Secure by default:**
    - Databases, Redis and storage are on private networking, with no public endpoints.
    - Services use managed identities, IAM roles or service accounts instead of keys wherever the cloud
      allows. Each service gets least-privilege roles, and the agents' database role stays read-only.
    - Encryption at rest, with an optional customer-managed key; TLS only; diagnostic logs on.
    - Secrets live in the cloud's vault and are referenced, not copied into Terraform state.
  - **Day one and day two:**
    - A bootstrap job (a Container Apps job, an ECS task or a Cloud Run job) runs the app migrations, loads
      the use-case pack and registers the prompts. It is the cloud's `make db` and `make prompts`.
    - Upgrades: raise the image tag, and the migration job runs before the new revision takes traffic.
    - Backups with a tested restore, log retention, budget alerts, and a cost estimate per profile (for
      example with Infracost) before anything is applied.
    - `terraform destroy` removes everything except what the client asks to keep.
  - **Images:** CI builds one backend image (each service is a different start command) and the web app
    bundle, tags and signs them per release, and pushes them to the cloud's registry.
  - **Kubernetes option (later):** a Helm chart for clients that standardise on AKS, EKS or GKE, with the
    same modules providing the data services around the cluster.
  - **Docs:** a how-to per cloud in `docs/how-to/`, linked from the onboarding runbook (theme 14): the
    prerequisites, the permissions the person running it needs, the variables to fill in, and the checks to
    run after apply.
- **Testing:**
  - On every change: `terraform fmt`, `validate`, `tflint` and a security scan (Checkov or Trivy) for all
    three clouds, plus `terraform test` with mocked providers for the variables and outputs.
  - Regularly and before each release: deploy the `pilot` profile to a sandbox on each cloud and run a smoke
    test, then destroy it. The test signs in, asks a question that cites data and a knowledge document,
    uploads and downloads a file, generates a file, and fires an alert that sends an email.
- **Order:**
  1. App prerequisites:
     - backend and web images;
     - configurable service addresses;
     - loaders that work without a superuser;
     - readiness checks the platforms can use;
     - `ObjectStore` adapters for Azure Blob Storage and Cloud Storage (themes 12 and 36).
  2. The `single-vm` profile on all three clouds: the fastest way to run a pilot in a client's tenancy.
  3. The full managed-services stack on one cloud end to end (the first pilot's cloud), with the shared
     variables and outputs and the smoke test.
  4. The other two clouds, against the same interface and the same smoke test.
  5. The `production` profile (high availability, private endpoints only, customer-managed keys, firewall,
     restore drill), then the Helm option.
- **Why:** pilots run in the client's own cloud, often under their security rules. Ready, tested modules
  turn infrastructure setup from weeks of one-off work into a variables file and an hour of apply, the same
  way on Azure, AWS and Google Cloud. They also give the client's platform team something they can review
  and repeat.

### 40. Product usage analytics: how people actually use the app
- **What:** see how people use the app, not only how much they ask:
  - the screens and panels they open;
  - the buttons and features they actually use (charts, Sources, citations, the document viewer, Stop,
    steering, regenerate, voice, uploads, generated files, alerts, settings);
  - how far they scroll through answers, and where they hesitate or give up;
  - how all of this differs by persona and workspace.

  This shows what to improve, simplify or remove, which features people never discover, and how adoption
  grows during a pilot.
- **Today:** everything is recorded per turn, on the server:
  - the admin Usage tab shows chat turns per day, a per-user breakdown, tokens and cost
    (`app.usage_ledger`), and agent and tool health;
  - 👍 / 👎 on each answer, the tool-call audit, and an MLflow trace for every turn.

  Nothing records what happens in the browser: clicks, navigation, scrolling, features opened, or flows
  started and abandoned.
- **Design:**
  - **Event catalog:** a small, typed set of product events in the web app:
    - `screen.viewed`;
    - `feature.used` (feature id and action: opened, clicked, submitted, dismissed);
    - `answer.viewed` (scroll depth reached, time on screen, which cards and citations were opened);
    - `flow.step` (for example: upload, ask, export; alert form opened, then saved);
    - `error.shown`.

    Each event carries:
    - a pseudonymous user id, the workspace, persona and session;
    - the conversation and message ids where they apply, so an event links to the turn and its trace;
    - the element id, client time, app version and device class.

    Events never carry the text of questions, answers or files, or anything typed into a field.
  - **Instrumented by attribute, not by hand:**
    - Interactive elements carry a stable `data-track` id (for example `sources.open`, `chart.export_csv`,
      `alert.check_now`), and one delegated listener records clicks on them.
    - A hook records screen and panel views.
    - An intersection observer records how far each answer was read and which cards came into view.
    - A test flags new buttons without a `data-track` id, so coverage keeps up with new features. Ids name
      features, never domain words.
  - **Collection:** events are batched in the browser and sent every few seconds, and on page hide
    (`sendBeacon`), to `POST /api/events`. The API checks each event against the catalog, stamps the user
    and workspace from the session, drops anything unknown and rate-limits. High-volume events such as
    scrolling are sampled.
  - **Storage behind a port:**
    - A `ProductAnalytics` port (theme 12).
    - The default adapter is an append-only `app.ui_events` table, partitioned by month, with daily
      rollups.
    - Further adapters for clients that already have an analytics tool: self-hosted PostHog, ClickHouse,
      Azure Application Insights, Google Analytics 4 or Amplitude.
  - **An admin Adoption tab:**
    - **Feature adoption:** which features each persona uses, how often and by how many people, and the
      features hardly anyone finds.
    - **Paths and funnels:** the common routes through the app and where people drop out (an upload never
      followed by a question; the alert form opened but not saved).
    - **Answer engagement:** scroll depth and time on answers, citations and Sources opened, charts
      expanded, follow-ups clicked versus typed. Joined with 👍 / 👎 and the trace, this shows which answers
      are read and trusted.
    - **Activity and retention:** daily and weekly active users per persona and workspace, and new users'
      first week (sign-in, guided tour, first question, first return).
    - **Click and scroll heatmaps** per screen, built from the events, with no screen recording.
    - Filters by date, persona, workspace and app version, and an export.
  - **Privacy and consent:**
    - Off until an admin turns it on for a workspace.
    - People are told, and can opt out in Settings (an account preference, theme 7). Browser privacy
      signals are honoured where the policy says so.
    - Pseudonymous ids in the analytics store, with the mapping kept in the app database, so a person's
      events can be exported or deleted on request.
    - Retention set by the admin (for example, raw events for 90 days and rollups for longer).
    - Per-person detail only for admins with a governance role. Everyone else sees aggregates with a
      minimum group size, and every view of per-person detail is audited.
    - No screen recording. If it is ever added, it comes with masking on by default and separate consent.
  - **Light:** a few kilobytes of script and no third-party script by default. Nothing slows the answer
    stream.
- **Order:**
  1. The event catalog, `data-track` ids on the main features, `/api/events`, `app.ui_events`, and the
     workspace setting and opt-out.
  2. The Adoption tab, starting with feature adoption, active users and answer engagement.
  3. Paths, funnels and heatmaps.
  4. Adapters for external analytics tools, plus feature flags and experiments (A/B tests) measured with the
     same events.
- **Why:** turn counts show how much the copilot is used, not how. In a pilot, what matters is which
  features people find and come back to, where they get stuck, and whether they open the evidence behind an
  answer. That evidence decides what to improve next, and shows adoption in numbers rather than anecdotes.

### 41. User profile: name, photo and personal details
- **What:** each person has a profile they manage themselves: their name, a profile photo and a few
  optional personal details. The photo becomes their avatar everywhere they appear: on each of their
  questions in the chat, the account badge in the sidebar, the admin Users list, and later on shared
  threads (theme 28) and alert emails (theme 4).
- **Today:**
  - A person has a display name, email, time zone and locale (`app.users`), plus the preferences in
    Settings (theme 7).
  - Their avatar is their initials on their role's colour (`AccountAvatar`), so an admin's questions show
    "PA".
  - Google sign-in records the account it came from, but not the person's photo.
- **Design:**
  - **A Profile section in Settings**, on the account (so it follows the person into every workspace):
    - Display name and preferred name (what the copilot calls them).
    - Optional details, each one left blank unless the person fills it in: job title, phone, date of birth
      (age is worked out from it, never stored as a number that goes stale), and a short "about me".
    - The list of fields is configuration, so a deployment can add or hide fields without code.
  - **Profile photo:**
    - Uploaded in Settings, with a square crop, or taken from the identity provider: the Google `picture`
      claim, or the Entra ID photo through Microsoft Graph once SSO arrives (theme 13). The person chooses
      which one to use.
    - Checked and cleaned on the server: images only, a size limit, re-encoded and resized (for example to
      256 and 64 pixels), and all metadata (location, camera details) removed.
    - Stored in the object store and served through the API with caching (and signed links once theme 36
      lands). Removing it returns to the initials.
    - Initials on the role colour remain the fallback whenever there is no photo or it fails to load.
  - **Avatar everywhere:** one avatar component and one `avatar_url` in `/api/me` and the user lists, so the
    chat, sidebar and admin screens stay consistent.
  - **Privacy:**
    - Personal details are the person's own: optional, visible only to them and to admins with a governance
      role, and part of a data export or deletion request.
    - Only the preferred name reaches the prompts, so the copilot can address the person by name. Age,
      phone and the other details are never sent to the model.
    - Admins can turn photos or individual fields off for a workspace, and remove a photo that breaks policy;
      every change by an admin is audited.
  - **Directory sync (later):** name, job title and photo kept current from the client's directory
    (Entra ID, Okta, Google Workspace) through SCIM or the provider's API, with fields the directory manages
    shown as read-only.
- **Order:**
  1. The profile fields and the Settings section, the photo upload, and the avatar on questions, the sidebar
     and the admin Users list.
  2. The photo and name from the sign-in provider (Google now, Entra ID with SSO).
  3. Admin controls per workspace, and directory sync.
- **Why:** people recognise themselves and each other by face and name faster than by initials, which
  matters most once threads are shared and alerts go out by email. Personal details stay optional and
  private, in line with principle 4.

---

## Suggested sequencing

The themes depend on each other, so foundations come first.

| Phase | Focus | Themes | Why this order |
|---|---|---|---|
| **A0. Quality gates** | Measurable, safe changes | 21 Number-grounding verifier · 32 Prompt release gate · 35 Guardrails (input screening, scope refusal, audit) | Small, and they make every later change measurable and safe to ship; guardrails need to be in place before real users |
| **A. Foundations** | Accuracy, portability, enterprise readiness | 10 Semantic layer · 9 Verified queries (✅ shipped) · 12 Ports & adapters (first ports) · 13 SSO + authorisation · 15 Deployment models · 25 Model routing · 26 Answer cache (✅ shipped) · 36 Signed file links | Everything after builds on governed metrics, swappable infrastructure and real identity; routing and caching cut cost per question; signed links must exist before files leave the app in alerts, scheduled outputs and connectors |
| **A+. Client fit** | Implement fast in a client's ecosystem | 16 Any data layer · 17 BI KPI extraction · 38 Live data (steps 1-3) · 39 Cloud infrastructure modules | Feeds the semantic layer from what the client already has; the biggest accelerator for onboarding. Ready infrastructure modules put a pilot in the client's own cloud in a day. Real feeds need incremental loads, relative periods and freshness before a pilot; event-driven reactions and change feeds (38 steps 4-5) come with phase C, which they feed |
| **B. Analytical depth** | Why and what-if | 2 Driver tree diagnostics (first increment ✅) · 1 Forecasting & simulation (first increment ✅) · 22 Clarify before running · 23 Data health · 24 Event annotations · 29 Drill-down · 37 External context (source APIs and curated sources first, open web later) | Turns the copilot from a reporter into an analyst; annotations, data health and market context explain what the internal numbers alone can't |
| **B+. Close the loop** | From answer to outcome | 27 Action register · 28 Share under recipient's access | Recommendations become tracked actions with measured impact; the first step towards decision records (20) |
| **C. Proactive** | Value without asking | 3 Automated insights · 4 Alerts (first increment ✅) · 6 Dashboards · 18 Embedded BI | Shares one scheduler and the driver tree; brings users back daily; embedded reports complete the one-stop view |
| **D. Personal** | Fits each user | 7 Settings (first increment ✅) · 41 User profile and photo · 8 Memory layer · 30 Floor mode · 31 Coaching mode | Low risk, high delight; memory benefits from usage data gathered in earlier phases (explicit preferences can start any time) |
| **E. Connected** | Work where users work | 5 Generated outputs · 11 Connectors & actions · 19 Enterprise context engine · 33 Copilot as MCP / A2A server · 34 Agent registry | Needs a solid permission and audit model (A) and good content to export (B, C) |
| **F. Decide** | Decision intelligence | 20 Decision intelligence | Combines diagnostics, simulation, context and actions into the decision loop |
| **Ongoing** | Trust and adoption | 13 PII, compliance, explainability · 14 Pilot readiness · 35 Guardrails (content, tool and output checks, admin tab, red-team set) · 40 Usage analytics (event capture and the Adoption tab before the first pilot) | Matures with every phase; each new capability (memory, actions, connectors) adds its guardrails and its usage events |

The order is a recommendation. Themes 7, 41 and 5 are small enough to bring forward whenever a pilot needs
them, and so is explicit semantic memory (wiring `app.user_preferences` into prompts, theme 8).
