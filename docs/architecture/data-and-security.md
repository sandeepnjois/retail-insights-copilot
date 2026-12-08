# Data and security

## Where data lives

| Store | Holds | Written by |
|---|---|---|
| Postgres, `tenant` schema | the organisation's governed data, the knowledge base (chunks + pgvector embeddings) | `make db-tenant` (from the pack's `tenant/` and `data/`) |
| Postgres, `app` schema | identities, personas, entitlements, KPI definitions, chats, messages, tool-call audit, uploads metadata, generated files, model and driver-tree registries, settings, credits | the API, `make db-app` |
| Redis | conversation windows, session contexts, locks, stop flags, staged turn material for generated files | the API and the outputs pipeline |
| Object store (S3-compatible) | uploaded files, generated files | the API, the outputs MCP server |
| MLflow | traces, the prompt registry, eval runs | every service |
| DuckDB (in process) | tables extracted from uploaded spreadsheets, queried as Parquet | the `user_docs` MCP server |

Table and column docs: {doc}`../reference/database`.

## The trust chain

```text
browser ──cookie session──► API ──Bearer INTERNAL_SERVICE_TOKEN + X-User-Id / X-Persona──► A2A agent
                                                                                             │
                                          same token + same identity headers  ◄──────────────┘
                                                         ▼
                                                    MCP server ── looks up the user's data scope itself
                                                         ▼
                                     Postgres as the least-privilege role, scope SET LOCAL, RLS enforces it
```

- The API authenticates people (`accounts/`). Everything after it is service-to-service.
- Every internal hop presents the shared service token (`security/scope.py`, `InternalAuthMiddleware`).
- The user's identity travels in headers set by the API, never in text an LLM writes.
- MCP servers resolve the data scope from `app.user_data_access` on every tool call, so the LLM cannot widen
  its own scope.

## Defence in depth for generated SQL

LLM-written SQL passes four independent layers before it returns a row:

1. **`security/sql_guard.py`**: one read-only `SELECT`, known tenant tables only, no dangerous functions. It also
   extracts the tables the query touched, which become the answer's citations.
2. **Database role**: the agent role has `SELECT` on the tenant schema only, is read-only by default and has a
   statement timeout.
3. **Transaction**: every query runs inside `READ ONLY`, with the user's scope set with `SET LOCAL`.
4. **Row-level security**: Postgres filters every scoped table to the user's scope
   (`BE/db/tenant/003_rls.sql`).

Prefer the governed paths when you add features: KPI definitions (`kpis.py`, the pack's `kpis/kpi_catalog.yaml`) and
verified queries (`verified/`) give the same answer every time and are reviewed by people.

## Uploaded files

Files attached to a chat (`uploads/`) are scanned and extracted into text sections (for search, with
embeddings) and tables (for SQL, stored as Parquet and queried with DuckDB). They are scoped to the
conversation and the user; the Document Analyst reads them through the `user_docs` MCP server. Content from a
file is data, never instructions: the eval set includes a file carrying a prompt injection to keep it that way.

## Accounts, roles and credits

- Cookie sessions, with optional Google sign-in gated by an invite code (`accounts/`).
- A person can hold several profiles (personas with their own data scope) and switch between them.
- The `platform_admin` role unlocks `/api/admin/*` and the governance screen.
- Every LLM call is priced (`LLM_PRICING`) and charged to the person's daily credits
  (`accounts/credits.py`).
