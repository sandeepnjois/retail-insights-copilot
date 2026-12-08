-- =====================================================================================
-- app schema · 019 · Guided tour prompts
--
-- The "take a quick tour" prompt is offered on a person's first few role entries (any role, counted per account,
-- TOUR_PROMPTS in accounts/repository.py) and never again once they have taken the tour. On the account row, so it
-- follows the person across roles, browsers and devices.
-- =====================================================================================

ALTER TABLE app.user_preferences ADD COLUMN IF NOT EXISTS tour_prompts smallint NOT NULL DEFAULT 0;
ALTER TABLE app.user_preferences ADD COLUMN IF NOT EXISTS tour_taken   boolean  NOT NULL DEFAULT false;

COMMENT ON COLUMN app.user_preferences.tour_prompts IS 'How many role entries have offered the guided tour.';
COMMENT ON COLUMN app.user_preferences.tour_taken IS 'The person started the guided tour (no more offers).';
