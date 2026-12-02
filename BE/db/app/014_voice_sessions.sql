-- =====================================================================================
-- app schema · 014 · Live voice sessions
--
-- One row per live voice call (speech-to-speech with the voice agent). The questions the agent passes to
-- the copilot are ordinary chat turns in `conversation_id`; this row records the call itself: model, voice,
-- duration, what it cost, and the spoken transcript (user and agent lines, including small talk that never
-- became a chat turn). Connected time is charged as ledger kind 'voice'.
-- =====================================================================================

CREATE TABLE app.voice_sessions (
    session_id       uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id          uuid          NOT NULL REFERENCES app.users ON DELETE CASCADE,
    conversation_id  uuid          REFERENCES app.conversations ON DELETE SET NULL,
    model            varchar(80)   NOT NULL,
    voice            varchar(40)   NOT NULL,
    started_at       timestamptz   NOT NULL DEFAULT now(),
    ended_at         timestamptz,
    seconds          integer,
    copilot_turns    integer       NOT NULL DEFAULT 0,
    cost_usd         numeric(12,6),
    end_reason       varchar(40),
    transcript       jsonb         NOT NULL DEFAULT '[]'
);
CREATE INDEX ix_voice_sessions_user ON app.voice_sessions (user_id, started_at DESC);
COMMENT ON TABLE app.voice_sessions IS 'Live voice calls: model, voice, duration, cost and spoken transcript. Copilot answers given during a call are normal chat turns in conversation_id.';

ALTER TABLE app.usage_ledger DROP CONSTRAINT usage_ledger_kind_check;
ALTER TABLE app.usage_ledger ADD CONSTRAINT usage_ledger_kind_check
    CHECK (kind IN ('chat_turn', 'suggestions', 'title', 'image', 'voice'));
