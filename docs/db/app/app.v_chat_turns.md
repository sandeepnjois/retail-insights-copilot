# app.v_chat_turns

## Description

One row per chat turn (assistant reply + the question it answers) with user, persona, latency, tokens, agents, tool-call counts, feedback and the MLflow trace id. Source for the admin usage dashboard and trace list.

<details>
<summary><strong>Table Definition</strong></summary>

```sql
CREATE VIEW v_chat_turns AS (
 SELECT a.message_id,
    a.conversation_id,
    c.title AS conversation_title,
    c.status AS conversation_status,
    u.user_id,
    u.username,
    u.display_name,
    p.persona_code,
    p.display_name AS persona_name,
    q.message_id AS question_message_id,
    ( SELECT string_agg((b.value ->> 'text'::text), '
'::text) AS string_agg
           FROM jsonb_array_elements(q.content) b(value)
          WHERE ((b.value ->> 'type'::text) = 'text'::text)) AS question,
    q.created_at AS asked_at,
    a.completed_at,
    a.status,
    a.model,
    a.stop_reason,
    a.latency_ms,
    a.input_tokens,
    a.output_tokens,
    COALESCE((a.metadata -> 'agents'::text), '[]'::jsonb) AS agents,
    COALESCE(((a.metadata ->> 'llm_calls'::text))::integer, 0) AS llm_calls,
    (a.metadata ->> 'trace_id'::text) AS trace_id,
    a.error,
    f.rating AS feedback_rating,
    f.comment AS feedback_comment,
    tc.tool_calls,
    tc.tool_errors
   FROM ((((((app.messages a
     JOIN app.messages q ON (((q.message_id = a.parent_message_id) AND ((q.role)::text = 'user'::text))))
     JOIN app.conversations c ON ((c.conversation_id = a.conversation_id)))
     JOIN app.users u ON ((u.user_id = c.user_id)))
     JOIN app.personas p ON ((p.persona_id = c.persona_id)))
     LEFT JOIN app.message_feedback f ON (((f.message_id = a.message_id) AND (f.user_id = c.user_id))))
     LEFT JOIN LATERAL ( SELECT (count(*))::integer AS tool_calls,
            (count(*) FILTER (WHERE ((t.status)::text <> 'success'::text)))::integer AS tool_errors
           FROM app.tool_calls t
          WHERE (t.message_id = a.message_id)) tc ON (true))
  WHERE ((a.role)::text = 'assistant'::text)
)
```

</details>

## Columns

| Name                | Type                     | Default | Nullable | Children | Parents | Comment |
| ------------------- | ------------------------ | ------- | -------- | -------- | ------- | ------- |
| message_id          | uuid                     |         | true     |          |         |         |
| conversation_id     | uuid                     |         | true     |          |         |         |
| conversation_title  | varchar(200)             |         | true     |          |         |         |
| conversation_status | varchar(10)              |         | true     |          |         |         |
| user_id             | uuid                     |         | true     |          |         |         |
| username            | varchar(60)              |         | true     |          |         |         |
| display_name        | varchar(120)             |         | true     |          |         |         |
| persona_code        | varchar(40)              |         | true     |          |         |         |
| persona_name        | varchar(80)              |         | true     |          |         |         |
| question_message_id | uuid                     |         | true     |          |         |         |
| question            | text                     |         | true     |          |         |         |
| asked_at            | timestamp with time zone |         | true     |          |         |         |
| completed_at        | timestamp with time zone |         | true     |          |         |         |
| status              | varchar(12)              |         | true     |          |         |         |
| model               | varchar(60)              |         | true     |          |         |         |
| stop_reason         | varchar(30)              |         | true     |          |         |         |
| latency_ms          | integer                  |         | true     |          |         |         |
| input_tokens        | integer                  |         | true     |          |         |         |
| output_tokens       | integer                  |         | true     |          |         |         |
| agents              | jsonb                    |         | true     |          |         |         |
| llm_calls           | integer                  |         | true     |          |         |         |
| trace_id            | text                     |         | true     |          |         |         |
| error               | jsonb                    |         | true     |          |         |         |
| feedback_rating     | smallint                 |         | true     |          |         |         |
| feedback_comment    | text                     |         | true     |          |         |         |
| tool_calls          | integer                  |         | true     |          |         |         |
| tool_errors         | integer                  |         | true     |          |         |         |

## Referenced Tables

| Name                                            | Columns | Comment                                                                                                                                                  | Type       |
| ----------------------------------------------- | ------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------- |
| [jsonb_array_elements](jsonb_array_elements.md) | 0       |                                                                                                                                                          |            |
| [app.messages](app.messages.md)                 | 16      | Messages as a tree (parent_message_id). Siblings = edits / regenerations. content = JSONB array of typed blocks (text, tool_use, tool_result, citation). | BASE TABLE |
| [app.conversations](app.conversations.md)       | 16      | Chat threads. Owned by one user, run under one persona (which fixes KPIs, data scope and system prompt for the thread).                                  | BASE TABLE |
| [app.users](app.users.md)                       | 16      | Application users. employee_id links to the tenant HR record; it is a soft reference because tenant data is reloaded independently.                      | BASE TABLE |
| [app.personas](app.personas.md)                 | 13      | Business personas (store manager, district manager). Drives default KPIs, data scope level, and the persona values the generic prompts are filled with.  | BASE TABLE |
| [app.message_feedback](app.message_feedback.md) | 6       |                                                                                                                                                          | BASE TABLE |
| [LATERAL](LATERAL.md)                           | 0       |                                                                                                                                                          |            |
| [app.tool_calls](app.tool_calls.md)             | 15      | Governance trail: what data/tool each assistant turn touched, under which store scope, with the exact SQL.                                               | BASE TABLE |

## Relations

![er](app.v_chat_turns.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
