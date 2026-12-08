-- =====================================================================================
-- app schema · 018 · Sign-in with an external identity provider (Google)
--
-- An account can sign in with a provider instead of (or as well as) a password. Each row links one provider
-- identity (its stable subject id, OIDC `sub`) to one account. The first Google sign-in links to the account with
-- the same verified email, or creates a new account when the person brings the invite code.
-- Accounts created this way have no row in app.user_credentials (no password) until one is set.
-- =====================================================================================

CREATE TABLE IF NOT EXISTS app.user_identities (
    provider      varchar(20)  NOT NULL,                 -- 'google'
    subject       varchar(255) NOT NULL,                 -- the provider's stable id for the person
    user_id       uuid         NOT NULL REFERENCES app.users ON DELETE CASCADE,
    email         varchar(254),                          -- as the provider reported it at the last sign-in
    created_at    timestamptz  NOT NULL DEFAULT now(),
    last_used_at  timestamptz,
    PRIMARY KEY (provider, subject)
);
CREATE INDEX IF NOT EXISTS user_identities_user_idx ON app.user_identities (user_id);

COMMENT ON TABLE app.user_identities IS 'External sign-in identities (e.g. Google) linked to accounts.';

ALTER TABLE app.users DROP CONSTRAINT IF EXISTS users_created_via_check;
ALTER TABLE app.users ADD CONSTRAINT users_created_via_check
    CHECK (created_via IN ('seed', 'signup', 'admin', 'profile', 'google'));
