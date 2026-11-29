-- =====================================================================================
-- app schema · 007 · Personas feed generic prompts instead of owning one
--
-- System prompts moved to the MLflow Prompt Registry as generic templates
-- (copilot.orchestrator, copilot.data_analyst, ...). A persona no longer carries a prompt; it
-- carries the persona-specific *values* those templates are filled with. They are read into
-- the user's session context (Redis) at sign-in, see prompts/session.py.
-- =====================================================================================

ALTER TABLE app.personas
    ADD COLUMN IF NOT EXISTS guidance          text,
    ADD COLUMN IF NOT EXISTS starter_questions jsonb  NOT NULL DEFAULT '[]',
    ADD COLUMN IF NOT EXISTS knowledge_refs    text[] NOT NULL DEFAULT '{}';

ALTER TABLE app.personas
    DROP COLUMN IF EXISTS system_prompt,
    DROP COLUMN IF EXISTS system_prompt_version;

COMMENT ON TABLE app.personas IS 'Business personas (store manager, district manager). Drives default KPIs, data scope level, and the persona values the generic prompts are filled with.';
COMMENT ON COLUMN app.personas.guidance IS 'How the assistant should work for this persona ({{persona_guidance}} in the orchestrator prompt).';
COMMENT ON COLUMN app.personas.starter_questions IS 'JSON array of example questions shown on the welcome screen and used for inline completion.';
COMMENT ON COLUMN app.personas.knowledge_refs IS 'Knowledge documents (e.g. SOP ids) this persona may read ({{knowledge_list}} in prompts).';
