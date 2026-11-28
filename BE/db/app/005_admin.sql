-- =====================================================================================
-- app schema · 005 · Governance: application roles + one row per chat turn
--
-- Roles are separate from personas on purpose. A persona is a *data scope* a user chats
-- under (conversations reference user_personas); a role grants access to application
-- features such as the admin screen. An admin needs no persona and sees no tenant data
-- through chat. They see usage, quality and traces of everyone's turns.
-- =====================================================================================

CREATE TABLE app.user_roles (
    user_id     uuid         NOT NULL REFERENCES app.users ON DELETE CASCADE,
    role        varchar(30)  NOT NULL CHECK (role IN ('platform_admin')),
    granted_by  varchar(60)  NOT NULL DEFAULT 'seed',
    granted_at  timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, role)
);
COMMENT ON TABLE app.user_roles IS 'Application roles (feature access), independent of personas (data scope). platform_admin = governance screen: usage, quality and agent traces.';

-- Admin dashboards filter turns by time across all conversations
CREATE INDEX ix_messages_assistant_time ON app.messages (created_at) WHERE role = 'assistant';

-- -------------------------------------------------------------------------------------
-- One row per chat turn: an assistant reply with the user question it answers.
-- Regenerating a reply is a new turn (it is a new agent run with its own trace).
-- -------------------------------------------------------------------------------------
CREATE VIEW app.v_chat_turns AS
SELECT a.message_id,
       a.conversation_id,
       c.title                                         AS conversation_title,
       c.status                                        AS conversation_status,
       u.user_id,
       u.username,
       u.display_name,
       p.persona_code,
       p.display_name                                  AS persona_name,
       q.message_id                                    AS question_message_id,
       (SELECT string_agg(b->>'text', E'\n') FROM jsonb_array_elements(q.content) b
         WHERE b->>'type' = 'text')                    AS question,
       q.created_at                                    AS asked_at,
       a.completed_at,
       a.status,
       a.model,
       a.stop_reason,
       a.latency_ms,
       a.input_tokens,
       a.output_tokens,
       COALESCE(a.metadata->'agents', '[]'::jsonb)     AS agents,
       COALESCE((a.metadata->>'llm_calls')::int, 0)    AS llm_calls,
       a.metadata->>'trace_id'                         AS trace_id,
       a.error,
       f.rating                                        AS feedback_rating,
       f.comment                                       AS feedback_comment,
       tc.tool_calls,
       tc.tool_errors
FROM app.messages a
JOIN app.messages q       ON q.message_id = a.parent_message_id AND q.role = 'user'
JOIN app.conversations c  ON c.conversation_id = a.conversation_id
JOIN app.users u          ON u.user_id = c.user_id
JOIN app.personas p       ON p.persona_id = c.persona_id
LEFT JOIN app.message_feedback f ON f.message_id = a.message_id AND f.user_id = c.user_id
LEFT JOIN LATERAL (
    SELECT count(*)::int                                    AS tool_calls,
           count(*) FILTER (WHERE t.status <> 'success')::int AS tool_errors
    FROM app.tool_calls t WHERE t.message_id = a.message_id
) tc ON true
WHERE a.role = 'assistant';
COMMENT ON VIEW app.v_chat_turns IS 'One row per chat turn (assistant reply + the question it answers) with user, persona, latency, tokens, agents, tool-call counts, feedback and the MLflow trace id. Source for the admin usage dashboard and trace list.';
