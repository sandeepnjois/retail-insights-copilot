# Add a database migration

The `app` schema holds chat history, so migrations are forward-only and non-destructive. Each one is a plain
SQL file applied once, in order, and recorded in `app.schema_migrations` by `BE/scripts/load_app_data.py`.

## 1. Write the file

Create `BE/db/app/NNN_short_name.sql` with the next number. Start it with the header the other migrations
use; the title line is what {doc}`/reference/database` shows:

```sql
-- =====================================================================================
-- app schema · NNN · Bookmarks
--
-- A person's saved answers. One row per (user, message); deleting a message deletes
-- its bookmarks.
-- =====================================================================================

CREATE TABLE IF NOT EXISTS app.bookmarks (
    user_id     uuid        NOT NULL REFERENCES app.users (user_id) ON DELETE CASCADE,
    message_id  uuid        NOT NULL REFERENCES app.messages (message_id) ON DELETE CASCADE,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, message_id)
);
```

Rules:

- **Never edit a migration that has been merged**: add a new one.
- **Make it safe to apply to a database with data in it**: `IF NOT EXISTS`, defaults for new `NOT NULL`
  columns, no `DROP` of anything holding user data.
- Comment each table and non-obvious column; tbls puts the comments in the schema docs.
- Tenant schema changes (`BE/db/tenant/`) are reloaded from scratch by `make db-tenant`; keep row-level
  security in `003_rls.sql` in step with any new scoped table.

## 2. Seed data (if any)

Seeds are upserts in `load_app_data.py`, from files in the pack (`usecases/<name>/`: `kpis/`, `security/`, `seed/`, `driver_trees/`). Keep admin edits: a
seed must not overwrite a row an admin changed.

## 3. Apply and document

```bash
make db-app      # applies new migrations, re-runs seeds, keeps chat history
make docs-db     # regenerate the tbls schema docs (docs/db) from the live database
```

Commit the regenerated `docs/db` with the migration.
