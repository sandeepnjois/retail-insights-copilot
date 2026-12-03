-- =====================================================================================
-- app schema · 017 · Chat model preference
--
-- The chat model a person answers with (Settings > Answers): one of the offered chat models
-- (config/chat_models.yaml + LLM_MODEL_ID). On the account row, so it follows the person into every role.
-- NULL = the default model (LLM_MODEL_ID). A model that is no longer offered falls back to the default.
-- =====================================================================================

ALTER TABLE app.user_preferences ADD COLUMN IF NOT EXISTS chat_model varchar(120);

COMMENT ON COLUMN app.user_preferences.chat_model IS 'Chat model for this person''s answers (one of the offered chat models); NULL = LLM_MODEL_ID.';
