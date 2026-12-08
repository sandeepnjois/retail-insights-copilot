# Architecture overview

The copilot is a set of small services that talk over three protocols:

- **HTTP + Server-Sent Events** between the browser and the API.
- **A2A** (Agent-to-Agent) between the orchestrator and the specialist agents.
- **MCP** (Model Context Protocol) between the agents and the tool servers that touch data.

Each layer has one job, and the boundaries are also the security boundaries: an LLM never holds a database
connection, and nothing an LLM writes decides whose data is read.

```mermaid
flowchart TB
    UI["UI<br/>React + Vite :5173"]
    API["API<br/>FastAPI :8010<br/>sessions, chats, SSE, admin"]
    ORCH["Copilot orchestrator<br/>LangGraph, in the API process"]
    subgraph Agents["A2A specialist agents (one process each)"]
        DA["Data Analyst :9101"]
        SA["Knowledge advisor :9102"]
        VD["Visualization Designer :9103"]
        DOC["Document Analyst :9104"]
        RB["Report Builder :9105"]
        SC["Scenario Analyst :9106"]
        DG["Diagnostic Analyst :9107"]
    end
    subgraph MCP["MCP servers (one process each)"]
        M1["tenant_data :8101"]
        M2["knowledge :8102"]
        M3["user_docs :8103"]
        M4["outputs :8104"]
        M5["models :8105"]
        M6["diagnostics :8106"]
    end
    subgraph Infra["Infrastructure (Docker)"]
        PG[("Postgres + pgvector")]
        RD[("Redis")]
        S3[("Object store")]
        ML[("MLflow")]
    end
    EXT["Model endpoints<br/>(hosted elsewhere; reference host :8201)"]
    AL["Alert scheduler :8107<br/>checks alerts as their owners"]
    LLM["LLM gateway<br/>(OpenAI-compatible)"]

    UI -- "HTTP / SSE" --> API --> ORCH
    ORCH -- A2A --> DA & SA & VD & DOC & RB & SC & DG
    DA --> M1
    SA --> M2
    DOC --> M3
    RB --> M4
    SC --> M5
    DG --> M6
    M5 -- HTTP --> EXT
    AL --> M1 & M6
    AL --> PG
    M1 & M2 & M6 --> PG
    M3 & M4 --> S3
    API --> PG & RD
    ORCH & Agents -.-> LLM
    API & Agents & MCP -.-> ML
```

## The layers

**UI** (`FE/`)
: React 19 and Vite. Renders the streamed answer, citations, chart and table cards, diagnoses, generated
  files, the admin screen and settings. Charts are Vega-Lite specs; the UI owns their presentation. See
  {doc}`frontend`.

**API** (`BE/src/.../api/`, `chat/`, `accounts/`, `admin/`, ...)
: Authenticates the user (cookie sessions), stores chats in Postgres, keeps a short conversation window in
  Redis, and runs each chat turn as a background task whose events stream to the browser over SSE. See
  {doc}`chat-turn`.

**Orchestrator** (`copilot/orchestrator.py`)
: A LangGraph agent running inside the API process. Its tools are the specialist agents: it plans, delegates
  (in parallel where it can), and writes the final answer with citations. It never touches data itself.

**Specialist agents** (`agents/`)
: Each is a small A2A server built from one `Specialist` definition: an agent card, a prompt name, an MCP
  server URL and a citation prefix. The LLM chooses which MCP tools to call and when it has enough. See
  {doc}`agents-and-tools`.

**MCP servers** (`mcp_servers/`)
: The only components that read data. They resolve the caller's identity and data scope from trusted headers
  (never from the LLM), run governed KPIs and guarded SQL under row-level security, search the knowledge base
  and uploaded files, render generated files, call predictive models and walk driver trees. See
  {doc}`data-and-security`.

**Infrastructure**
: Postgres (tenant data, knowledge base embeddings, the `app` schema), Redis (conversation window, session
  context, locks, stop flags, staged turn material), an S3-compatible object store (uploads, generated files)
  and MLflow (traces, prompt registry, eval runs).

**Alert scheduler** (`alerts/worker.py`)
: Its own process. Checks the alerts people set in chat on their schedule, through the same MCP tools and under
  each owner's access, and delivers what fires. See {doc}`alerts`.

## Design principles

These are the rules that shaped the code. New code should follow them too.

1. **Generic core, domain in configuration.** No organisation, industry or persona wording in code, prompts,
   UI text or tests. Domain values come from the use-case profile and seed data. See
   {doc}`prompts-and-use-cases`.
2. **Identity is never decided by an LLM.** The API authenticates; user id and persona travel as trusted
   headers with a shared service token; MCP servers look up the data scope themselves; Postgres RLS enforces
   it.
3. **Governed first, generated second.** Prefer governed KPI definitions and approved (verified) SQL over
   free-form SQL; every number in an answer is cited back to the result it came from.
4. **The model decides what, the app decides how.** The LLM chooses what to chart or which tool to call;
   validation (`vizspec.py`, `sql_guard.py`, the outputs checks) and presentation (theme, layout) belong to
   the app.
5. **Everything is traced.** One MLflow trace per chat turn, across every process. See {doc}`observability`.
6. **New infrastructure goes behind an interface.** Vendor SDKs stay at the edges so the core can move to
   another cloud or tool stack (see the ports and adapters theme in the {doc}`/project/roadmap`).

## Read next

- {doc}`chat-turn`: one question, step by step, end to end.
- {doc}`backend`: every backend package and module with its purpose.
