-- =====================================================================================
-- app schema · 003 · Conversational chat (modelled on Claude / ChatGPT)
--
--  conversations  - a thread in the sidebar, owned by one user, run under one persona
--  messages       - a TREE, not a list. Each message points at its parent:
--                     root (system) -> user -> assistant -> user -> assistant ...
--                   * Edit a user message     -> new sibling user message (same parent)
--                   * Regenerate an answer    -> new sibling assistant message
--                   conversations.current_leaf_message_id marks the branch on screen;
--                   the thread shown = walk parents from the leaf up to the root.
--  content        - JSONB array of typed blocks (Anthropic-style):
--                     {"type":"text","text":"..."}
--                     {"type":"tool_use","id":"toolu_..","name":"run_kpi","input":{..}}
--                     {"type":"tool_result","tool_use_id":"toolu_..","content":[..],"is_error":false}
--                     {"type":"citation","source":"SOP-SM-001","section":"5.4","quote":"..."}
--                   Tool calls live inside the assistant turn (like Claude.ai shows them).
--  tool_calls     - audit log of every data access / retrieval a turn performed.
--  message_feedback - thumbs up / down with reasons.
-- =====================================================================================

CREATE TABLE app.conversations (
    conversation_id          uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id                uuid         NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    user_id                  uuid         NOT NULL,
    persona_id               uuid         NOT NULL,
    title                    varchar(200),                      -- NULL until auto-titled
    title_source             varchar(10)  NOT NULL DEFAULT 'auto' CHECK (title_source IN ('auto','user')),
    model                    varchar(60),                       -- default model for new turns
    current_leaf_message_id  uuid,
    status                   varchar(10)  NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived','deleted')),
    is_pinned                boolean      NOT NULL DEFAULT false,
    metadata                 jsonb        NOT NULL DEFAULT '{}', -- e.g. client, data scope snapshot
    created_at               timestamptz  NOT NULL DEFAULT now(),
    updated_at               timestamptz  NOT NULL DEFAULT now(),
    last_message_at          timestamptz,
    archived_at              timestamptz,
    deleted_at               timestamptz,                       -- soft delete (retention / audit)
    FOREIGN KEY (user_id, persona_id) REFERENCES app.user_personas (user_id, persona_id),
    CHECK ((status = 'deleted') = (deleted_at IS NOT NULL))
);
CREATE INDEX ix_conversations_sidebar ON app.conversations (user_id, status, is_pinned DESC, last_message_at DESC);
COMMENT ON TABLE app.conversations IS 'Chat threads. Owned by one user, run under one persona (which fixes KPIs, data scope and system prompt for the thread).';
CREATE TRIGGER trg_conversations_updated BEFORE UPDATE ON app.conversations FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();

CREATE TABLE app.messages (
    message_id         uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id    uuid         NOT NULL REFERENCES app.conversations ON DELETE CASCADE,
    parent_message_id  uuid,
    role               varchar(10)  NOT NULL CHECK (role IN ('system','user','assistant')),
    content            jsonb        NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(content) = 'array'),
    status             varchar(12)  NOT NULL DEFAULT 'complete'
                       CHECK (status IN ('pending','streaming','complete','error','cancelled')),
    -- generation details (assistant messages)
    model              varchar(60),
    stop_reason        varchar(30),                             -- end_turn, max_tokens, tool_use, ...
    input_tokens       integer      CHECK (input_tokens >= 0),
    output_tokens      integer      CHECK (output_tokens >= 0),
    latency_ms         integer      CHECK (latency_ms >= 0),
    error              jsonb,
    metadata           jsonb        NOT NULL DEFAULT '{}',      -- prompt version, data scope, client info
    created_at         timestamptz  NOT NULL DEFAULT clock_timestamp(),
    completed_at       timestamptz,
    search_tsv         tsvector GENERATED ALWAYS AS (
                         to_tsvector('english'::regconfig,
                                     jsonb_path_query_array(content, '$[*] ? (@.type == "text").text'))
                       ) STORED,
    UNIQUE (conversation_id, message_id),
    -- parent must live in the same conversation
    FOREIGN KEY (conversation_id, parent_message_id) REFERENCES app.messages (conversation_id, message_id) ON DELETE CASCADE,
    -- the root of every conversation is the system message, and only the root is
    CHECK ((role = 'system') = (parent_message_id IS NULL)),
    CHECK (status <> 'complete' OR jsonb_array_length(content) > 0),
    CHECK (role = 'assistant' OR (model IS NULL AND output_tokens IS NULL AND stop_reason IS NULL))
);
CREATE UNIQUE INDEX ux_messages_one_root ON app.messages (conversation_id) WHERE parent_message_id IS NULL;
CREATE INDEX ix_messages_parent       ON app.messages (parent_message_id, created_at);
CREATE INDEX ix_messages_conversation ON app.messages (conversation_id, created_at);
CREATE INDEX ix_messages_search       ON app.messages USING gin (search_tsv);
COMMENT ON TABLE app.messages IS 'Messages as a tree (parent_message_id). Siblings = edits / regenerations. content = JSONB array of typed blocks (text, tool_use, tool_result, citation).';
COMMENT ON COLUMN app.messages.search_tsv IS 'Full-text index over text blocks; powers "search chats".';

-- Leaf pointer must reference a message of the same conversation (deferred: insert both in one tx)
ALTER TABLE app.conversations
  ADD CONSTRAINT fk_conversation_current_leaf
  FOREIGN KEY (conversation_id, current_leaf_message_id)
  REFERENCES app.messages (conversation_id, message_id) DEFERRABLE INITIALLY DEFERRED;

-- Turn-taking rule (same as the Claude Messages API): user follows system/assistant,
-- assistant follows user.
CREATE OR REPLACE FUNCTION app.messages_validate() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent_role text;
BEGIN
  IF NEW.parent_message_id IS NULL THEN
    RETURN NEW;
  END IF;
  SELECT role INTO parent_role FROM app.messages WHERE message_id = NEW.parent_message_id;
  IF NEW.role = 'user' AND parent_role NOT IN ('system','assistant') THEN
    RAISE EXCEPTION 'user message must follow a system or assistant message (parent is %)', parent_role;
  ELSIF NEW.role = 'assistant' AND parent_role <> 'user' THEN
    RAISE EXCEPTION 'assistant message must follow a user message (parent is %)', parent_role;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER trg_messages_validate BEFORE INSERT ON app.messages
  FOR EACH ROW EXECUTE FUNCTION app.messages_validate();

-- New message becomes the active branch and bumps the thread in the sidebar
CREATE OR REPLACE FUNCTION app.messages_after_insert() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE app.conversations
     SET current_leaf_message_id = NEW.message_id,
         last_message_at = CASE WHEN NEW.role = 'system' THEN last_message_at ELSE NEW.created_at END
   WHERE conversation_id = NEW.conversation_id;
  RETURN NULL;
END $$;
CREATE TRIGGER trg_messages_after_insert AFTER INSERT ON app.messages
  FOR EACH ROW EXECUTE FUNCTION app.messages_after_insert();

-- -------------------------------------------------------------------------------------
-- Audit of tool / data access performed while producing an assistant message
-- -------------------------------------------------------------------------------------
CREATE TABLE app.tool_calls (
    tool_call_id     uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    message_id       uuid         NOT NULL REFERENCES app.messages ON DELETE CASCADE,
    tool_use_id      varchar(64)  NOT NULL,                     -- matches the tool_use block id in content
    tool_name        varchar(60)  NOT NULL,                     -- run_kpi, run_sql, search_sops, ...
    input            jsonb        NOT NULL DEFAULT '{}',
    output           jsonb,
    status           varchar(10)  NOT NULL CHECK (status IN ('success','error','denied')),
    sql_text         text,                                      -- exact SQL executed against tenant data
    row_count        integer,
    data_scope       varchar(8)[] NOT NULL DEFAULT '{}',        -- store_ids the call was restricted to
    duration_ms      integer,
    error_message    text,
    created_at       timestamptz  NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (message_id, tool_use_id)
);
CREATE INDEX ix_tool_calls_message ON app.tool_calls (message_id);
COMMENT ON TABLE app.tool_calls IS 'Governance trail: what data/tool each assistant turn touched, under which store scope, with the exact SQL.';

-- -------------------------------------------------------------------------------------
-- Feedback (thumbs up / down) on assistant messages
-- -------------------------------------------------------------------------------------
CREATE TABLE app.message_feedback (
    message_id   uuid         NOT NULL REFERENCES app.messages ON DELETE CASCADE,
    user_id      uuid         NOT NULL REFERENCES app.users ON DELETE CASCADE,
    rating       smallint     NOT NULL CHECK (rating IN (-1, 1)),
    reasons      text[]       NOT NULL DEFAULT '{}',            -- incorrect, not_grounded, too_long, helpful, ...
    comment      text,
    created_at   timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (message_id, user_id)
);

-- -------------------------------------------------------------------------------------
-- Read helpers
-- -------------------------------------------------------------------------------------
-- Active thread (root -> leaf) with sibling navigation info ("< 2 / 3 >" in the UI)
CREATE OR REPLACE FUNCTION app.get_thread(p_conversation_id uuid, p_leaf_message_id uuid DEFAULT NULL)
RETURNS TABLE (depth int, message_id uuid, parent_message_id uuid, role varchar, content jsonb,
               status varchar, model varchar, created_at timestamptz,
               sibling_index int, sibling_count int)
LANGUAGE sql STABLE AS $$
  WITH RECURSIVE path AS (
    SELECT m.*, 0 AS hops
    FROM app.messages m
    WHERE m.conversation_id = p_conversation_id
      AND m.message_id = COALESCE(p_leaf_message_id,
            (SELECT current_leaf_message_id FROM app.conversations WHERE conversation_id = p_conversation_id))
    UNION ALL
    SELECT m.*, path.hops + 1
    FROM app.messages m JOIN path ON m.message_id = path.parent_message_id
  ),
  sib AS (
    SELECT s.message_id,
           ROW_NUMBER() OVER (PARTITION BY s.parent_message_id ORDER BY s.created_at)::int AS sibling_index,
           COUNT(*)     OVER (PARTITION BY s.parent_message_id)::int                       AS sibling_count
    FROM app.messages s
    WHERE s.conversation_id = p_conversation_id
  )
  SELECT (MAX(p.hops) OVER () - p.hops)::int, p.message_id, p.parent_message_id, p.role, p.content,
         p.status, p.model, p.created_at, sib.sibling_index, sib.sibling_count
  FROM path p JOIN sib USING (message_id)
  ORDER BY 1
$$;
COMMENT ON FUNCTION app.get_thread IS 'Messages on the active branch (or the branch ending at p_leaf_message_id), root first, with sibling position for edit/regenerate navigation.';

-- Sidebar listing
CREATE OR REPLACE VIEW app.v_conversation_list AS
SELECT c.conversation_id, c.user_id, u.username, p.persona_code, c.title, c.status, c.is_pinned,
       c.created_at, c.last_message_at,
       (SELECT COUNT(*) FROM app.messages m WHERE m.conversation_id = c.conversation_id AND m.role <> 'system') AS message_count
FROM app.conversations c
JOIN app.users u    ON u.user_id = c.user_id
JOIN app.personas p ON p.persona_id = c.persona_id
WHERE c.status <> 'deleted';
