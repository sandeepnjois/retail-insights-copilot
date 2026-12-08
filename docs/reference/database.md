# Database

Postgres 17 with pgvector holds two schemas:

- **`tenant`**: the organisation's governed data and its knowledge base (document chunks with embeddings).
  Agent-generated SQL reads it as the least-privilege role `POSTGRES_AGENT_USER`, under row-level security.
- **`app`**: data the application owns: identities and entitlements, KPI definitions, chats and messages,
  the tool-call audit, uploads, generated files, the model and driver-tree registries, settings, credits.

Migrations are plain numbered SQL files, applied once and tracked in `app.schema_migrations` by
`make db-app` (non-destructive, keeps chat history). See {doc}`../how-to/add-migration`.

## Full schema (tables, columns, relations)

The column-level schema docs with ER diagrams are generated from the live database by
[tbls](https://github.com/k1LoW/tbls) with `make docs-db` and published with this site:

- [Database schema overview](../db/index.html)

## App schema migrations

```{migrations} BE/db/app
```

## Tenant schema migrations

```{migrations} BE/db/tenant
```
