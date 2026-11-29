-- =====================================================================================
-- app schema · 008 · Sign-in, self sign-up and daily credits
--
--   user_credentials  password hash (scrypt) per user; users without a row cannot sign in
--   auth_sessions     server-side sessions; the browser holds only an opaque HttpOnly cookie,
--                     the table stores its SHA-256, so a database leak doesn't leak sessions
--   usage_ledger      the cost of every LLM call made for a user (chat turn, suggestions,
--                     title), in USD, on the user's local calendar day. Daily credits are
--                     computed from it: credits used = sum(cost_usd) / USD_PER_CREDIT.
-- =====================================================================================

ALTER TABLE app.users
    ADD COLUMN IF NOT EXISTS created_via        varchar(10)  NOT NULL DEFAULT 'seed'
        CHECK (created_via IN ('seed', 'signup', 'admin')),
    ADD COLUMN IF NOT EXISTS daily_credit_limit numeric(8,2) CHECK (daily_credit_limit >= 0);
COMMENT ON COLUMN app.users.daily_credit_limit IS 'Per-user override of the daily credit allowance (NULL = CREDITS_PER_DAY).';

-- New users get the persona's pinned KPIs; the seed marks them here (was only in personas.yaml)
ALTER TABLE app.persona_kpis ADD COLUMN IF NOT EXISTS is_pinned boolean NOT NULL DEFAULT false;

CREATE TABLE app.user_credentials (
    user_id          uuid         PRIMARY KEY REFERENCES app.users ON DELETE CASCADE,
    password_hash    text         NOT NULL,              -- scrypt$n$r$p$salt$hash (base64)
    failed_attempts  smallint     NOT NULL DEFAULT 0,
    locked_until     timestamptz,
    updated_at       timestamptz  NOT NULL DEFAULT now()
);
COMMENT ON TABLE app.user_credentials IS 'Password sign-in. Ten wrong passwords in a row lock the account for 15 minutes.';

CREATE TABLE app.auth_sessions (
    token_hash    char(64)     PRIMARY KEY,               -- sha256 hex of the cookie value
    user_id       uuid         NOT NULL REFERENCES app.users ON DELETE CASCADE,
    created_at    timestamptz  NOT NULL DEFAULT now(),
    last_seen_at  timestamptz  NOT NULL DEFAULT now(),
    expires_at    timestamptz  NOT NULL,
    user_agent    varchar(300),
    ip            varchar(64),
    metered       boolean      NOT NULL DEFAULT true      -- false only for local scripts (chat_cli, eval runs)
);
CREATE INDEX ix_auth_sessions_user ON app.auth_sessions (user_id);
COMMENT ON TABLE app.auth_sessions IS 'Signed-in sessions. Sliding expiry; deleted on sign-out. metered=false: a session minted by a local script with database access (chat_cli, eval runs); its turns use no daily credits.';

CREATE TABLE app.usage_ledger (
    entry_id       bigserial     PRIMARY KEY,
    user_id        uuid          NOT NULL REFERENCES app.users ON DELETE CASCADE,
    message_id     uuid          REFERENCES app.messages ON DELETE SET NULL,
    kind           varchar(20)   NOT NULL CHECK (kind IN ('chat_turn', 'suggestions', 'title')),
    model          varchar(80)   NOT NULL,
    input_tokens   integer       NOT NULL DEFAULT 0,
    output_tokens  integer       NOT NULL DEFAULT 0,
    cost_usd       numeric(12,6) NOT NULL,
    usage_date     date          NOT NULL,                -- the user's local calendar day
    created_at     timestamptz   NOT NULL DEFAULT now()
);
CREATE INDEX ix_usage_ledger_user_day ON app.usage_ledger (user_id, usage_date);
COMMENT ON TABLE app.usage_ledger IS 'LLM cost per user and call, priced from LLM_PRICING. Daily credits = sum(cost_usd) / USD_PER_CREDIT.';
