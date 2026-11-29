-- =====================================================================================
-- app schema · 011 · Semantic answer cache
--
-- The first question of a chat (no files) is looked up here before any agent runs. A hit needs:
--   the same scope (tenant, persona, exact store set), model, data version and context version,
--   prompt versions that are still the ones served, embedding similarity above the threshold,
--   and exactly the same distinguishing terms (numbers, periods, top/bottom, why/what, stores,
--   KPIs, categories, ...): similar wording alone is not enough ("August" vs "September").
-- A hit copies the source answer (text, charts, sources) into the new turn without LLM calls.
-- =====================================================================================

CREATE TABLE app.answer_cache (
    entry_id            uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid          NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    scope_key           text          NOT NULL,
    persona_code        varchar(40)   NOT NULL,
    data_scope          varchar(8)[]  NOT NULL DEFAULT '{}',
    user_id             uuid          NOT NULL REFERENCES app.users ON DELETE CASCADE,
    question            text          NOT NULL,
    question_norm       text          NOT NULL,
    entities            text[]        NOT NULL DEFAULT '{}',
    embedding           vector(1536)  NOT NULL,
    source_message_id   uuid          NOT NULL REFERENCES app.messages ON DELETE CASCADE,
    model               varchar(80)   NOT NULL,
    prompts             jsonb         NOT NULL DEFAULT '[]',
    data_version        char(32)      NOT NULL,
    context_version     char(32)      NOT NULL,
    hits                integer       NOT NULL DEFAULT 0,
    last_hit_at         timestamptz,
    created_at          timestamptz   NOT NULL DEFAULT now(),
    expires_at          timestamptz   NOT NULL,
    invalidated_at      timestamptz,
    invalidated_reason  varchar(40)
);
CREATE INDEX ix_answer_cache_lookup ON app.answer_cache (scope_key, data_version, expires_at) WHERE invalidated_at IS NULL;
CREATE INDEX ix_answer_cache_source ON app.answer_cache (source_message_id);
CREATE INDEX ix_answer_cache_embedding ON app.answer_cache USING hnsw (embedding vector_cosine_ops);
COMMENT ON TABLE app.answer_cache IS 'Semantic answer cache: first questions of chats and the answers they got, reused for the same question in the same scope while data, prompts and model are unchanged.';
COMMENT ON COLUMN app.answer_cache.scope_key IS 'tenant | persona | sorted store ids: answers are shared only between users entitled to exactly the same data.';
COMMENT ON COLUMN app.answer_cache.entities IS 'Distinguishing terms of the question (numbers, periods, ranking and question words, domain terms). Must match exactly for a hit.';
COMMENT ON COLUMN app.answer_cache.prompts IS 'Registry prompt versions the answer was produced with; a hit requires each to still be the version served.';
COMMENT ON COLUMN app.answer_cache.data_version IS 'Fingerprint of writes to the tenant data and the KPI / persona definitions when the answer was produced.';
COMMENT ON COLUMN app.answer_cache.context_version IS 'Fingerprint of the use-case profile (prompt variables) when the answer was produced.';
COMMENT ON COLUMN app.answer_cache.invalidated_reason IS 'thumbs_down | refreshed | flushed';
