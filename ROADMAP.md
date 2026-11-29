# Retail Insights Copilot: Vision & Roadmap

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
| Chat | Persona-aware chat (store and district managers), streaming answers, history as a message tree (edit/regenerate), pinned and recent sessions, a Redis context window |
| Agents | A LangGraph orchestrator delegates over **A2A** to specialist agents: Data Analyst, SOP Advisor, Document Analyst and Visualization Designer. Each uses **MCP** tools |
| Data | Governed KPIs (`app.kpi_definitions`), guarded LLM-written SQL (sqlglot guard, read-only role, Postgres row-level security by store) |
| Knowledge | SOP retrieval (pgvector + full-text, RRF) with section citations |
| Your files | Uploads (PDF, PowerPoint, Word, Excel, CSV, text) stored in S3-compatible storage. Text is searchable; spreadsheets are queried with sandboxed DuckDB SQL. A per-user library |
| Answers | Inline citations (`[D#]` data, `[S#]` SOP, `[U#]` uploads), LLM-designed Vega-Lite charts, data cards, CSV export |
| Assistance | "Ask next" follow-up questions; inline completion of domain terms and past questions; voice in (STT) and out (TTS) |
| Governance | Admin screen: usage dashboard, an MLflow trace of every turn across all services, a tool-call audit with the exact SQL and store scope, 👍/👎 linked to traces |
| Prompts | Generic agent prompts versioned in the MLflow Prompt Registry, editable without a deploy. Use-case and persona specifics are variables from a use-case profile and a per-user session context in Redis. Every trace is linked to the prompt versions it used |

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
   redacted. Everything an agent does is audited.
5. **Meet users where they work.** Answers can become decks, dashboards, alerts and actions in the
   tools they already use.
6. **Fit the client's ecosystem, don't replace it.** Reuse their data layer, the KPI logic in their BI
   tools, and their reports, so the copilot becomes the one place to work with all of them.

---

## Roadmap themes

Each theme lists what it is, why it matters, how it fits the current architecture, and open questions.

### 1. What-if simulation & forecasting (predictive)
- **What:** "What will sales look like next quarter?", "What if we cut weekday labor hours by 10%?",
  "If out-of-stocks drop to 3%, what does conversion do?"
- **How:**
  - Add a model registry: forecasting, elasticity and driver-based simulation models, versioned and
    evaluated, e.g. in MLflow, which already runs here.
  - Expose the models through a **`forecasting` MCP server**: `list_models`, `forecast`, `simulate`
    (scenario inputs, then outputs with prediction intervals).
  - Add a **Scenario Analyst** A2A agent that turns a question into scenario parameters, runs
    baseline and scenario, and explains the difference.
  - Charts show actuals, forecast and intervals. Scenarios can be saved and compared.
- **Builds on:** the driver tree (theme 2) for driver-based simulation, and the semantic layer
  (theme 10) for consistent inputs.
- **Open questions:**
  - Which model families come first (statistical baseline vs. ML)?
  - How do we show uncertainty to non-analysts?
  - How do we let clients bring their own models?

### 2. Diagnostic analysis with a KPI driver tree
- **What:** a governed hierarchy of how each primary KPI breaks down into secondary and tertiary
  drivers. For example: net sales = traffic × conversion × ATV; ATV = units per transaction × average
  unit retail; conversion is driven by in-stock, staffing and queue time. Why-questions are answered
  by walking that tree.
- **How:**
  - Define the tree in the KPI catalog (`data/kpis/kpi_catalog.yaml`), with parent/child edges, the
    decomposition type (multiplicative, additive, influence) and a governed query per node.
  - Store it in the app schema and manage it in admin.
  - A **diagnostic** tool walks the tree from the KPI in question. It measures each driver against a
    baseline (prior period, plan, peer stores) and attributes the change: variance decomposition for
    multiplicative and additive nodes, correlation and evidence for influence nodes. It goes deeper only
    where a driver actually moved.
  - The answer shows the path it took ("Net sales -4.1% ← conversion -2.3 pts ← footwear in-stock
    88%") as an interactive tree, linked to the SOP that governs the root cause.
- **Why first among the analytics themes:** it replaces today's prompt-only root-cause guidance with
  a deterministic, explainable method, and it is the backbone for simulation and automated insights.

### 3. Automated insights (proactive)
- **What:** a scheduled engine that scans each user's scope and publishes a ranked, bulleted feed
  ("📉 S103 conversion fell for 3 weeks; driver: weekday coverage"). Each item opens a chat with
  the context loaded.
- **How:**
  - A scheduler (port: `Scheduler`) runs detectors: threshold breaches, anomalies, trend changes,
    peer outliers and plan gaps.
  - Detectors run over governed KPIs and the driver tree. An LLM ranks, deduplicates and writes up
    the findings, with citations as in chat.
  - New table `app.insights`, with read and dismiss state and feedback so the ranking learns.
  - Shown on the welcome screen and in dashboards, with optional email or Teams digests.

### 4. Alerts
- **What:** users set alerts in natural language ("tell me when shrink at S104 goes above 3%", "weekly
  if any store is RED on sales vs plan"). Each alert compiles into a governed rule.
- **How:**
  - Table `app.alert_rules` (KPI, scope, condition, cadence, channel).
  - Evaluated by the same scheduler as insights. Delivered in-app and through notification adapters
    (email, Teams/Slack, mobile push).
  - Each alert links to a diagnostic answer explaining *why* it fired.
  - Admin can see and manage everyone's alerts.

### 5. Generated outputs: reports, decks, PDFs, images and infographics
- **What:** "Turn this into a 5-slide deck for my WBR", "Export this as a PDF report", "Make an
  infographic of Q3".
- **How:**
  - A **Report Builder** agent assembles answers, charts and data cards into a document model, then
    renders it through output adapters: PPTX (python-pptx), PDF, DOCX, PNG/SVG infographic.
  - Uses client brand templates.
  - Files are stored in the object store and appear in the user's library next to their uploads.

### 6. Dashboards
- **What:** pin any answer, chart or KPI card to a personal dashboard that refreshes on open. A quick
  glance when the user comes back.
- **How:**
  - A pinned item stores its *recipe*, meaning the governed query or verified SQL plus its chart spec,
    not a snapshot.
  - Each refresh re-runs under the viewer's current entitlements (row-level security still applies).
  - Layouts in `app.dashboards`. Optional sharing within a team, plus a "what changed since your last
    visit" strip fed by automated insights.

### 7. User settings & personalisation
- **What:**
  - Appearance: theme, density, font family and size.
  - Answer style: concise vs. detailed, showing SQL, units and number format.
  - Voice: STT language, TTS voice and speed, auto read-aloud.
  - Default persona and store, notification channels, quiet hours.
- **How:**
  - Extend `app.user_preferences`, which already holds custom instructions, response style and
    `show_sql`.
  - Add a settings screen. Preferences flow into prompts, voice calls and UI tokens.

### 8. User memory
- **What:** the assistant remembers what matters across sessions:
  - **Episodic:** "last week we looked at S104 shrink and agreed on locked fixtures".
  - **Distilled / semantic:** "prefers weekly views", "focuses on footwear", "uses 'comp' to mean
    comparable-store sales".
- **How:**
  - After a conversation, a memory job distils candidate memories. These are stored with provenance
    and an expiry, and are retrieved by relevance at the start of each turn.
  - Users can see, edit and delete their memories.
  - Memory never widens data access: entitlements are always resolved fresh.

### 9. Verified queries (known-good SQL)
- **What:** stop regenerating SQL for questions that have already been answered well.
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
  | `ObjectStore` | S3 API (RustFS) | AWS S3, Azure Blob, GCS, MinIO |
  | `Cache` / `Lock` | Redis | Memorystore, ElastiCache, in-process |
  | `Tracing` | MLflow | Langfuse, Phoenix, OpenTelemetry backends |
  | `IdentityProvider` | dev header | OIDC: Entra ID, Okta, Auth0, Google |
  | `Scheduler` / `Notifier` | (new) | Cron, Celery, cloud schedulers; email, Teams, Slack |

- **How:**
  - Introduce the ports incrementally, starting with LLM, analytics store and identity.
  - Keep MCP and A2A as the external contracts, since they are already vendor-neutral.
  - Configuration selects the adapters.
  - Ship container images with Helm/Terraform modules for each major cloud, plus a single-node
    "appliance" deployment for pilots.

### 13. Trust: security, privacy, compliance & explainability
- **Authentication:** OIDC/SAML SSO replaces the dev `X-User` header. Service-to-service auth moves to
  short-lived signed tokens (mTLS or workload identity).
- **Authorisation:** role- and attribute-based access shared by chat, dashboards, insights,
  connectors and admin. Entitlements are synced from the client's HR/IAM.
- **PII:**
  - Detection and redaction for prompts, tool results, traces and logs.
  - Data-minimisation policies per tenant.
  - Retention and deletion of chats, uploads and memories.
- **Security:** prompt-injection defences for documents and connectors, rate limiting, secrets in a
  vault, tenant isolation (schema or database per tenant), and dependency and container scanning.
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
  - Infrastructure-as-code modules for each cloud, and configuration-driven tenants. A tenant's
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
  - External: news and RSS feeds, market and weather data.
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

## Suggested sequencing

The themes depend on each other, so foundations come first.

| Phase | Focus | Themes | Why this order |
|---|---|---|---|
| **A. Foundations** | Accuracy, portability, enterprise readiness | 10 Semantic layer · 9 Verified queries · 12 Ports & adapters (first ports) · 13 SSO + authorisation · 15 Deployment models | Everything after builds on governed metrics, swappable infrastructure and real identity |
| **A+. Client fit** | Implement fast in a client's ecosystem | 16 Any data layer · 17 BI KPI extraction | Feeds the semantic layer from what the client already has; the biggest accelerator for onboarding |
| **B. Analytical depth** | Why and what-if | 2 Driver tree diagnostics · 1 Forecasting & simulation | Turns the copilot from a reporter into an analyst |
| **C. Proactive** | Value without asking | 3 Automated insights · 4 Alerts · 6 Dashboards · 18 Embedded BI | Shares one scheduler and the driver tree; brings users back daily; embedded reports complete the one-stop view |
| **D. Personal** | Fits each user | 7 Settings · 8 Memory | Low risk, high delight; memory benefits from usage data gathered in earlier phases |
| **E. Connected** | Work where users work | 5 Generated outputs · 11 Connectors & actions · 19 Enterprise context engine | Needs a solid permission and audit model (A) and good content to export (B, C) |
| **F. Decide** | Decision intelligence | 20 Decision intelligence | Combines diagnostics, simulation, context and actions into the decision loop |
| **Ongoing** | Trust and adoption | 13 PII, compliance, explainability · 14 Pilot readiness | Matures with every phase |

The order is a recommendation. Themes 7 and 5 are small enough to bring forward whenever a pilot needs
them.
