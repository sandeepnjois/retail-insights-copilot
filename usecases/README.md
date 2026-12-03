# Use-case packs

The platform (`BE/`, `FE/`, the prompt templates, the app schema migrations, the eval runner) is use-case agnostic: it
names no industry, table, column, persona or document. Everything that belongs to one client lives in a **pack**, a
folder here. A deployment serves one pack:

```bash
USECASE=retail          # in .env: serve usecases/retail/ (empty = the only pack in usecases/)
USECASE_DIR=/path/pack  # or a pack folder anywhere
```

`retail/` is the reference pack (a synthetic outdoor retailer: stores in a district, fiscal weeks, SOPs). Copy it to
start a new one.

## What a pack contains

| Path | What | Read by |
|---|---|---|
| `usecase.yaml` | the profile: prompt variables, agent cards, the **binding** (below), web-app wording and theme, vocabulary, brand, speech rules, `leak_terms` | everything, via `insights_copilot/usecase.py` |
| `tenant/*.sql` | the client's tables (into schema `tenant`) and their RLS policies | `make db-tenant` |
| `data/*.csv` | the tenant data, one CSV per table | `make db-tenant` |
| `knowledge/**/*.md` | knowledge documents: markdown with YAML front matter (`doc_id`, `title`, `version`, `applies_to`, ...) | `make db-tenant` (chunked + embedded) |
| `kpis/kpi_catalog.yaml` | governed KPI definitions, SQL templates, thresholds (`default` + `by_scope` overrides) | `make db-app` |
| `seed/personas.yaml` | tenant row, personas (guidance, starter questions, scope level), driver / pinned KPIs, knowledge grants | `make db-app` |
| `security/user_access.csv` | seeded users: persona and one row per scope unit (`scope_id`, `scope_group`, `access_level`) | `make db-app` |
| `security/app_roles.csv` | application roles (e.g. `platform_admin`) | `make db-app` |
| `driver_trees/*.yaml` | KPI driver trees (diagnosis blueprints) | `make db-app` |
| `seed/models.yaml` | predictive models to register on first load | `make db-app` |
| `seed/demo.py` | optional demo conversations, `demo(conn, ctx)` | `make db-demo` |
| `model_host/` | optional reference model host (`ric-model/v1`), started with the backend | `make up`, `make models` |
| `eval/` | golden set (`golden_set/*.csv`), attachments (`fixtures/`), `eval_config.yaml` (users), `judge_context.md` | `make eval`, `make eval-check` |
| `scripts/` | optional data generator / validator | `make data`, `make validate` |
| `tests/` | the pack's own tests (run with the platform's: `make test`) | `make test` |
| `docs/db/`, `.tbls/` | schema docs for this deployment | `make docs` |

## The binding

The `binding` section of `usecase.yaml` maps the platform's generic concepts onto the tenant's data. Identifiers are
plain table / column names (they are checked, then interpolated into SQL).

```yaml
binding:
  scope:            # the unit a user's data access is made of (a store, a branch, a clinic, an account, ...)
    table: dim_store
    id: store_id            # unit id column; RLS filters it with tenant.allowed_scope()
    name: store_name
    group_id: district_id   # optional grouping (region, division, ...)
    group_name: district_name
    attributes: [store_format, city]
    words: {unit: store, units: stores, group: district}
  period:           # the numbered time grain agents, KPI trends, driver trees and verified queries count in
    column: fiscal_week
    name: fiscal week
    names: fiscal weeks
    calendar: {start: 2026-02-01, days: 7, max: 53}   # period n starts at start + (n-1)*days
    data: {first: 27, last: 39}                        # periods loaded
  app_db:           # the app schema's names for its scope columns (the app DB follows the deployment)
    {scope_column: store_id, group_column: district_id, knowledge_refs_column: sop_refs}
  knowledge: {folder: knowledge, pattern: "*.md", reference_regex: "DOC-\\d+"}
  tenant:           # load order, reconciliation checks (each returns 0), RLS checks run as the agent role
    ddl: [tenant/001_schema.sql, tenant/002_rls.sql]
    tables: [...]
    checks: {...}
    rls_checks: [...]
  data:             # what the data tools tell the agents: instructions, data period, SQL guidance, examples
    instructions: ...
    guidance: [...]
    examples: {kpi_code: ..., result_title: ..., data_request: ...}
```

The binding's words also become prompt variables (`{{scope_unit}}`, `{{scope_unit_singular}}`, `{{scope_group}}`,
`{{period_name}}`, `{{period_names}}`) and fill the MCP tool descriptions (`{units}`, `{period}`, `{example:...}`), so
the LLM reads the tenant's own terms.

### The scope contract (RLS)

For every agent query the platform sets, inside a READ ONLY transaction as the least-privilege role:

| Setting | Value |
|---|---|
| `app.allowed_scope` | the user's scope unit ids (from `app.user_data_access`, never from the LLM) |
| `app.access_level` | the persona's data scope level (the pack's own values) |
| `app.persona` | the persona code |

`tenant.allowed_scope()` (platform, `BE/db/tenant/000_platform.sql`) returns the ids. The pack's policies decide how to
use them, e.g. `CREATE POLICY ... USING (store_id = ANY (tenant.allowed_scope()))`. No setting means no rows. The
knowledge tables (`kb_documents`, `kb_chunks`) and the agent role's grants are the platform's
(`BE/db/tenant/900_knowledge.sql`).

## Lift and shift to a new client

1. `cp -r usecases/retail usecases/<client>` and delete what doesn't apply (`seed/demo.py`, `model_host/`, `scripts/`,
   `tests/`, `docs/`).
2. **Data**: write `tenant/001_schema.sql` (tables, with `COMMENT`s: the agents read them), `tenant/002_rls.sql`
   (policies on the unit column) and put one CSV per table in `data/`.
3. **Binding**: point `binding.scope` / `binding.period` at your tables, list `binding.tenant.tables` in load order and
   add reconciliation / RLS checks. Write `binding.data` (schema guidance and examples for the agents).
4. **Profile**: `context` (assistant and organisation description, data topics, calendar notes, knowledge name), the
   agent cards and notes under `agents`, `scope_labels`, `vocabulary`, `ui` (product name, wording, theme, currency),
   `outputs.brand`, `speech`, and `leak_terms` (your domain words, which must never appear in platform code).
5. **People and governance**: personas in `seed/personas.yaml`, users in `security/*.csv`, KPIs in
   `kpis/kpi_catalog.yaml`, knowledge documents in `knowledge/`, driver trees, models.
6. `.env`: `USECASE=<client>` and this deployment's names (`COMPOSE_PROJECT_NAME`, `POSTGRES_DB`, `S3_UPLOADS_BUCKET`,
   `MLFLOW_EXPERIMENT`).
7. `make infra db` (tenant data + knowledge embeddings + RLS checks, app schema + seeds, prompts), `make test`, `make up`.

The app schema (`BE/db/app`) is the deployment's: if a client's app database names its scope columns differently, set
`binding.app_db` instead of changing code.

## Rules

- Platform code never names a domain. `BE/tests/test_usecase_agnostic.py` fails when any pack's `leak_terms` appear in
  `BE/src`, `FE/src` or the prompt templates.
- Platform tests use a non-retail fixture pack (`BE/tests/fixtures/clinics/`) to prove the generic paths.
- A `usecase.yaml` change reaches users after their session context is rebuilt (Admin → flush session contexts).
