-- =====================================================================================
-- app schema · 016 · User settings & personalisation (roadmap theme 7)
--
-- app.user_preferences (001) already held custom instructions, response style and show_sql, but nothing read them.
-- This adds appearance, number format, voice and start-up settings. Who a row belongs to:
--
--   the account (the person: a seeded user, or the account behind <account>~<profile> workspaces)
--       appearance, answer style, number format, custom instructions, show SQL, voice, default profile
--       -> the same in every role the person works in
--   the workspace (one role of the person, <account>~<profile>)
--       focus_scope -> one item of that role's data scope (the default focus)
--   (for a seeded user the account and the workspace are the same row)
--
-- Read by: the session context (prompt variable {{user_preferences}}), the voice endpoints (read-aloud voice,
-- dictation language, live-voice voice), the answer cache key (a non-default answer style gets its own cache) and
-- the UI (theme, density, font, text size, reading speed, auto read-aloud, show SQL).
-- Nothing here is specific to a use case: the default focus is an item of whatever the data scope is made of.
-- =====================================================================================

ALTER TABLE app.user_preferences
    ADD COLUMN theme             varchar(10)  NOT NULL DEFAULT 'system'      CHECK (theme IN ('system', 'light', 'dark')),
    ADD COLUMN density           varchar(12)  NOT NULL DEFAULT 'comfortable' CHECK (density IN ('comfortable', 'compact')),
    ADD COLUMN font_family       varchar(10)  NOT NULL DEFAULT 'default'     CHECK (font_family IN ('default', 'system', 'serif')),
    ADD COLUMN font_size         varchar(10)  NOT NULL DEFAULT 'medium'      CHECK (font_size IN ('small', 'medium', 'large')),
    ADD COLUMN number_format     varchar(10)  NOT NULL DEFAULT 'full'        CHECK (number_format IN ('full', 'compact')),
    ADD COLUMN stt_language      varchar(12)  NOT NULL DEFAULT 'auto'        CHECK (stt_language ~ '^(auto|[a-z]{2,3}(-[A-Z]{2})?)$'),
    ADD COLUMN tts_voice         varchar(40),
    ADD COLUMN tts_speed         numeric(3,2) NOT NULL DEFAULT 1.00          CHECK (tts_speed BETWEEN 0.75 AND 1.50),
    ADD COLUMN auto_read_aloud   boolean      NOT NULL DEFAULT false,
    ADD COLUMN live_voice        varchar(40),
    ADD COLUMN default_profile   varchar(60),
    ADD COLUMN focus_scope       varchar(40);

ALTER TABLE app.user_preferences
    ADD CONSTRAINT user_preferences_custom_instructions_len CHECK (length(custom_instructions) <= 1500);

COMMENT ON TABLE app.user_preferences IS 'Per-person settings (on the account row: appearance, answers, voice, start-up) and per-role settings (on the workspace row: focus_scope). Read into prompts as {{user_preferences}}, by the voice endpoints and by the UI.';
COMMENT ON COLUMN app.user_preferences.custom_instructions IS 'The user''s own instructions on how answers should be written (max 1500 chars). Added to the orchestrator prompt as preferences; never overrides ground rules, data access or citations.';
COMMENT ON COLUMN app.user_preferences.response_style IS 'concise | balanced | detailed: answer length and depth.';
COMMENT ON COLUMN app.user_preferences.number_format IS 'full (12,345) | compact (12.3k) for numbers written in answers.';
COMMENT ON COLUMN app.user_preferences.show_sql IS 'Open the query behind each data source by default in the Sources panel.';
COMMENT ON COLUMN app.user_preferences.stt_language IS 'Dictation language sent to speech-to-text (auto = detect).';
COMMENT ON COLUMN app.user_preferences.tts_voice IS 'Read-aloud voice (one of TTS_VOICES); NULL = the default TTS_VOICE.';
COMMENT ON COLUMN app.user_preferences.tts_speed IS 'Read-aloud playback speed (browser playback rate).';
COMMENT ON COLUMN app.user_preferences.live_voice IS 'Live voice agent voice (one of VOICE_AGENT_VOICES); NULL = VOICE_AGENT_VOICE.';
COMMENT ON COLUMN app.user_preferences.default_profile IS 'Accounts that work in several profiles: the profile to open after sign-in (NULL = ask).';
COMMENT ON COLUMN app.user_preferences.focus_scope IS 'Workspace row only: the default focus, one item of the workspace''s data scope; questions that name no part of the scope are about it.';
