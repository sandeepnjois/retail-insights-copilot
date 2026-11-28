# retail_copilot · app schema

## Tables

| Name                                                    | Columns | Comment                                                                                                                                                                                                                        | Type       |
| ------------------------------------------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------- |
| [app.schema_migrations](app.schema_migrations.md)       | 2       |                                                                                                                                                                                                                                | BASE TABLE |
| [app.tenants](app.tenants.md)                           | 7       | Client organisations. data_schema names the Postgres schema holding that tenant's operational data.                                                                                                                            | BASE TABLE |
| [app.personas](app.personas.md)                         | 12      | Business personas (store manager, district manager). Drives default KPIs, data scope level and the assistant system prompt.                                                                                                    | BASE TABLE |
| [app.users](app.users.md)                               | 12      | Application users. employee_id links to the tenant HR record; it is a soft reference because tenant data is reloaded independently.                                                                                            | BASE TABLE |
| [app.user_personas](app.user_personas.md)               | 5       | Which personas a user may act as. A user picks one per conversation; is_default selects it for new chats.                                                                                                                      | BASE TABLE |
| [app.user_data_access](app.user_data_access.md)         | 8       | One row per store a user may see. RLS policies on tenant tables will filter store_id against this table.                                                                                                                       | BASE TABLE |
| [app.user_preferences](app.user_preferences.md)         | 6       |                                                                                                                                                                                                                                | BASE TABLE |
| [app.kpi_definitions](app.kpi_definitions.md)           | 20      | Governed KPI definitions (semantic layer). The assistant should compute KPIs from sql_template rather than inventing formulas.                                                                                                 | BASE TABLE |
| [app.kpi_thresholds](app.kpi_thresholds.md)             | 4       | Green/red cut-offs per KPI, optionally per store (format-specific targets). Between the two = AMBER.                                                                                                                           | BASE TABLE |
| [app.persona_kpis](app.persona_kpis.md)                 | 4       |                                                                                                                                                                                                                                | BASE TABLE |
| [app.user_kpis](app.user_kpis.md)                       | 9       | KPIs a user sees under a given persona. Seeded from persona_kpis; user customisations (pin, hide, reorder, add) are preserved on reseed.                                                                                       | BASE TABLE |
| [app.v_user_kpi_targets](app.v_user_kpi_targets.md)     | 16      | Resolved KPI targets per user, persona and accessible store.                                                                                                                                                                   | VIEW       |
| [app.conversations](app.conversations.md)               | 16      | Chat threads. Owned by one user, run under one persona (which fixes KPIs, data scope and system prompt for the thread).                                                                                                        | BASE TABLE |
| [app.messages](app.messages.md)                         | 16      | Messages as a tree (parent_message_id). Siblings = edits / regenerations. content = JSONB array of typed blocks (text, tool_use, tool_result, citation).                                                                       | BASE TABLE |
| [app.tool_calls](app.tool_calls.md)                     | 15      | Governance trail: what data/tool each assistant turn touched, under which store scope, with the exact SQL.                                                                                                                     | BASE TABLE |
| [app.message_feedback](app.message_feedback.md)         | 6       |                                                                                                                                                                                                                                | BASE TABLE |
| [app.v_conversation_list](app.v_conversation_list.md)   | 10      |                                                                                                                                                                                                                                | VIEW       |
| [tenant.dim_store](tenant.dim_store.md)                 | 16      | Store master. One row per store. Store format drives structural KPI differences (e.g. mall stores convert lower).                                                                                                              | BASE TABLE |
| [tenant.dim_employee](tenant.dim_employee.md)           | 13      | Employees active at any point in FY2026 Q3. store_id is NULL for district staff. Used for headcount and turnover (DM_05).                                                                                                      | BASE TABLE |
| [app.user_roles](app.user_roles.md)                     | 4       | Application roles (feature access), independent of personas (data scope). platform_admin = governance screen: usage, quality and agent traces.                                                                                 | BASE TABLE |
| [app.v_chat_turns](app.v_chat_turns.md)                 | 27      | One row per chat turn (assistant reply + the question it answers) with user, persona, latency, tokens, agents, tool-call counts, feedback and the MLflow trace id. Source for the admin usage dashboard and trace list.        | VIEW       |
| [app.user_uploads](app.user_uploads.md)                 | 22      | Files a user uploaded for ad-hoc analysis (their library). Original bytes in the S3-compatible object store at storage_bucket/storage_key; text in app.upload_chunks; spreadsheet sheets as Parquet tables listed in `tables`. | BASE TABLE |
| [app.upload_chunks](app.upload_chunks.md)               | 9       | Extracted text of user uploads, one chunk per page / slide / section / sheet summary, embedded for hybrid (semantic + keyword) search.                                                                                         | BASE TABLE |
| [app.conversation_uploads](app.conversation_uploads.md) | 4       | Files attached to a chat. Once attached (with a user message) a file is available to every later turn of that conversation.                                                                                                    | BASE TABLE |

## Stored procedures and functions

| Name                              | ReturnType | Arguments                                                         | Type     |
| --------------------------------- | ---------- | ----------------------------------------------------------------- | -------- |
| app.touch_updated_at              | trigger    |                                                                   | FUNCTION |
| app.kpi_status                    | text       | p_kpi_id uuid, p_store_id character varying, p_value numeric      | FUNCTION |
| app.messages_validate             | trigger    |                                                                   | FUNCTION |
| app.messages_after_insert         | trigger    |                                                                   | FUNCTION |
| app.get_thread                    | record     | p_conversation_id uuid, p_leaf_message_id uuid DEFAULT NULL::uuid | FUNCTION |
| app.conversation_uploads_validate | trigger    |                                                                   | FUNCTION |

## Relations

![er](schema.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
