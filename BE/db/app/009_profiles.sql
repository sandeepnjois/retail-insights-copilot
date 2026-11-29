-- =====================================================================================
-- app schema · 009 · Accounts try any demo profile, each in a private workspace
--
-- An account (a real person who signed up) has no persona of its own. After signing in they
-- pick a *profile*: one of the seeded persona users (e.g. Daniel Okafor, Store Manager, S101).
-- Picking it the first time creates a *workspace* for that account: an app.users row with
--   account_user_id -> the account     profile_of -> the demo user it mirrors
-- and a copy of the profile's persona, data access and KPIs. All existing machinery (row-level
-- security, chat history, uploads, prompts) keys on the workspace's user_id, so each person's
-- chats stay private and correctly scoped, and every turn records who (the account) used which
-- profile (the workspace). Credits are counted per account across all of its workspaces.
-- =====================================================================================

ALTER TABLE app.users
    ADD COLUMN IF NOT EXISTS account_user_id uuid REFERENCES app.users ON DELETE CASCADE,
    ADD COLUMN IF NOT EXISTS profile_of      uuid REFERENCES app.users ON DELETE SET NULL;
COMMENT ON COLUMN app.users.account_user_id IS 'Set on a workspace: the account (real person) it belongs to. NULL for accounts and seeded users.';
COMMENT ON COLUMN app.users.profile_of IS 'Set on a workspace: the seeded persona user whose persona and data access it mirrors.';

ALTER TABLE app.users DROP CONSTRAINT IF EXISTS users_created_via_check;
ALTER TABLE app.users ADD CONSTRAINT users_created_via_check
    CHECK (created_via IN ('seed', 'signup', 'admin', 'profile'));

-- A workspace shares its account's email; uniqueness applies to accounts only.
DROP INDEX IF EXISTS app.ux_users_email;
CREATE UNIQUE INDEX ux_users_email ON app.users (tenant_id, lower(email)) WHERE account_user_id IS NULL;
CREATE UNIQUE INDEX ux_users_workspace ON app.users (account_user_id, profile_of) WHERE account_user_id IS NOT NULL;

-- The workspace a signed-in session is currently using (NULL = choosing a profile)
ALTER TABLE app.auth_sessions
    ADD COLUMN IF NOT EXISTS acting_user_id uuid REFERENCES app.users ON DELETE SET NULL;
