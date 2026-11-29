# app.tool_calls

## Description

Governance trail: what data/tool each assistant turn touched, under which store scope, with the exact SQL.

## Columns

| Name          | Type                     | Default                      | Nullable | Children                                                    | Parents                         | Comment                                                                                   |
| ------------- | ------------------------ | ---------------------------- | -------- | ----------------------------------------------------------- | ------------------------------- | ----------------------------------------------------------------------------------------- |
| tool_call_id  | uuid                     | gen_random_uuid()            | false    | [app.verified_query_sources](app.verified_query_sources.md) |                                 |                                                                                           |
| message_id    | uuid                     |                              | false    |                                                             | [app.messages](app.messages.md) |                                                                                           |
| tool_use_id   | varchar(64)              |                              | false    |                                                             |                                 |                                                                                           |
| tool_name     | varchar(60)              |                              | false    |                                                             |                                 |                                                                                           |
| input         | jsonb                    | '{}'::jsonb                  | false    |                                                             |                                 |                                                                                           |
| output        | jsonb                    |                              | true     |                                                             |                                 |                                                                                           |
| status        | varchar(10)              |                              | false    |                                                             |                                 |                                                                                           |
| sql_text      | text                     |                              | true     |                                                             |                                 |                                                                                           |
| row_count     | integer                  |                              | true     |                                                             |                                 |                                                                                           |
| data_scope    | varchar(8)[]             | '{}'::character varying[]    | false    |                                                             |                                 |                                                                                           |
| duration_ms   | integer                  |                              | true     |                                                             |                                 |                                                                                           |
| error_message | text                     |                              | true     |                                                             |                                 |                                                                                           |
| created_at    | timestamp with time zone | clock_timestamp()            | false    |                                                             |                                 |                                                                                           |
| agent_name    | varchar(40)              | 'copilot'::character varying | false    |                                                             |                                 | copilot (orchestrator) \| data_analyst \| sop_advisor \| document_analyst \| viz_designer |
| a2a_task_id   | varchar(64)              |                              | true     |                                                             |                                 | A2A task id when the call was made by a remote specialist agent.                          |

## Constraints

| Name                                  | Type        | Definition                                                                                                                              |
| ------------------------------------- | ----------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| tool_calls_status_check               | CHECK       | CHECK (((status)::text = ANY ((ARRAY['success'::character varying, 'error'::character varying, 'denied'::character varying])::text[]))) |
| tool_calls_message_id_fkey            | FOREIGN KEY | FOREIGN KEY (message_id) REFERENCES app.messages(message_id) ON DELETE CASCADE                                                          |
| tool_calls_pkey                       | PRIMARY KEY | PRIMARY KEY (tool_call_id)                                                                                                              |
| tool_calls_message_id_tool_use_id_key | UNIQUE      | UNIQUE (message_id, tool_use_id)                                                                                                        |

## Indexes

| Name                                  | Definition                                                                                                                                                |
| ------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| tool_calls_pkey                       | CREATE UNIQUE INDEX tool_calls_pkey ON app.tool_calls USING btree (tool_call_id)                                                                          |
| tool_calls_message_id_tool_use_id_key | CREATE UNIQUE INDEX tool_calls_message_id_tool_use_id_key ON app.tool_calls USING btree (message_id, tool_use_id)                                         |
| ix_tool_calls_message                 | CREATE INDEX ix_tool_calls_message ON app.tool_calls USING btree (message_id)                                                                             |
| ix_tool_calls_agent                   | CREATE INDEX ix_tool_calls_agent ON app.tool_calls USING btree (agent_name, created_at)                                                                   |
| ix_tool_calls_verified                | CREATE INDEX ix_tool_calls_verified ON app.tool_calls USING btree (((input ->> 'query_id'::text))) WHERE ((tool_name)::text = 'run_verified_query'::text) |

## Relations

![er](app.tool_calls.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
