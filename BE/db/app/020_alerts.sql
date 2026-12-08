-- =====================================================================================
-- app schema · 020 · Alerts (roadmap theme 4)
--
-- People set alerts in their own words ("tell me when <KPI> at <unit> goes above 3", "weekly if any of my units is
-- RED on <KPI>"). Each one is compiled into a governed rule on a governed KPI (app.kpi_definitions): which KPI, which
-- part of the owner's data scope, the condition, the window of periods, how often it is checked and where it is
-- delivered. A scheduler checks due rules under the owner's row-level security; a rule that is met records an event
-- (with a driver-tree diagnosis of why, when a tree covers the KPI) and delivers it in-app, by email or to a chat
-- channel webhook.
--
--   alert_rules ─< alert_events ─< alert_deliveries   one event per firing (dedup per rule version + period +
--        │                                             the scope units that breached), one delivery per channel
--        └─< alert_audit                               created / edited / paused / resumed / deleted / checked, by whom
--
-- The owner is the workspace (one role of a person: its persona and data scope). Notification settings (email on/off,
-- chat webhook, quiet hours) are personal, on the account row of app.user_preferences. Nothing here names a use case:
-- scope units are generic ids of the use-case pack's scope binding.
-- =====================================================================================

CREATE TABLE IF NOT EXISTS app.alert_rules (
    rule_id         uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid          NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    user_id         uuid          NOT NULL REFERENCES app.users ON DELETE CASCADE,     -- the workspace that owns it
    persona_code    varchar(40)   NOT NULL,                                            -- its data scope is resolved per check
    name            varchar(160)  NOT NULL,
    kpi_id          uuid          NOT NULL REFERENCES app.kpi_definitions ON DELETE CASCADE,
    condition       varchar(10)   NOT NULL CHECK (condition IN ('above', 'below', 'status', 'rises', 'falls')),
    threshold       numeric(14,4),                                                     -- above/below: KPI units; rises/falls: the change
    change_basis    varchar(10)   NOT NULL DEFAULT 'percent' CHECK (change_basis IN ('percent', 'absolute')),
    statuses        text[]        NOT NULL DEFAULT '{}',                               -- status: e.g. {RED} or {AMBER,RED}
    scope_ids       text[]        NOT NULL DEFAULT '{}',                               -- empty = the owner's whole data scope
    combine         varchar(10)   NOT NULL DEFAULT 'each' CHECK (combine IN ('each', 'overall')),
    window_periods  smallint      NOT NULL DEFAULT 1 CHECK (window_periods BETWEEN 1 AND 26),
    cadence         varchar(10)   NOT NULL DEFAULT 'weekly' CHECK (cadence IN ('daily', 'weekly', 'monthly')),
    channels        text[]        NOT NULL DEFAULT '{in_app}',
    enabled         boolean       NOT NULL DEFAULT true,
    version         integer       NOT NULL DEFAULT 1,                                  -- +1 on every edit of the rule
    origin          varchar(10)   NOT NULL DEFAULT 'chat' CHECK (origin IN ('chat', 'form', 'admin')),
    request_text    text,                                                              -- the user's own words
    source_message_id uuid,                                                            -- the chat answer that created it
    next_run_at     timestamptz   NOT NULL DEFAULT now(),
    last_run_at     timestamptz,
    last_status     varchar(10)   NOT NULL DEFAULT 'new' CHECK (last_status IN ('new', 'ok', 'firing', 'no_data', 'error')),
    last_result     jsonb         NOT NULL DEFAULT '{}',                               -- what the last check saw
    last_error      text,
    fired_count     integer       NOT NULL DEFAULT 0,
    last_fired_at   timestamptz,
    created_by      uuid          REFERENCES app.users ON DELETE SET NULL,
    updated_by      uuid          REFERENCES app.users ON DELETE SET NULL,
    created_at      timestamptz   NOT NULL DEFAULT now(),
    updated_at      timestamptz   NOT NULL DEFAULT now(),
    CHECK (condition = 'status' OR threshold IS NOT NULL),
    CHECK (condition <> 'status' OR cardinality(statuses) > 0),
    CHECK (channels <@ ARRAY['in_app', 'email', 'chat']::text[] AND 'in_app' = ANY(channels))
);
CREATE OR REPLACE TRIGGER trg_alert_rules_updated BEFORE UPDATE ON app.alert_rules FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();
CREATE INDEX IF NOT EXISTS ix_alert_rules_user ON app.alert_rules (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_alert_rules_due ON app.alert_rules (next_run_at) WHERE enabled;
COMMENT ON TABLE app.alert_rules IS 'Alerts: governed rules compiled from what a user asked for (KPI, scope, condition, window, cadence, channels). Checked by the alert scheduler under the owner''s row-level security.';
COMMENT ON COLUMN app.alert_rules.scope_ids IS 'Scope units the rule watches (ids of the use-case pack''s scope unit). Empty = all the owner''s units. Narrowed to the owner''s current access on every check; never widens it.';
COMMENT ON COLUMN app.alert_rules.combine IS 'each = every unit is checked on its own (the rule fires for any unit that meets it); overall = the KPI rolled up across the units.';
COMMENT ON COLUMN app.alert_rules.window_periods IS 'The rule looks at the latest N complete periods of the pack''s time grain together (rises/falls compare them with the N periods before).';
COMMENT ON COLUMN app.alert_rules.threshold IS 'above/below: a KPI value in the KPI''s unit. rises/falls: the change vs the previous window, in percent or in KPI units (change_basis).';

CREATE TABLE IF NOT EXISTS app.alert_events (
    event_id        uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    rule_id         uuid          NOT NULL REFERENCES app.alert_rules ON DELETE CASCADE,
    user_id         uuid          NOT NULL REFERENCES app.users ON DELETE CASCADE,
    rule_version    integer       NOT NULL,
    period_key      varchar(20)   NOT NULL,                                            -- the window, e.g. '39' or '36-39'
    breach_key      text          NOT NULL,                                            -- the units that met the rule ('*' = overall)
    title           text          NOT NULL,
    message         text          NOT NULL,
    breaches        jsonb         NOT NULL DEFAULT '[]',                               -- [{scope_id, name, value, previous, status, text}]
    detail          jsonb         NOT NULL DEFAULT '{}',                               -- kpi, condition, window dates
    diagnosis       jsonb,                                                             -- the driver-tree walk's headline + root causes
    conversation_id uuid          REFERENCES app.conversations ON DELETE SET NULL,     -- the chat that explains it ("Why?")
    fired_at        timestamptz   NOT NULL DEFAULT now(),
    read_at         timestamptz,
    dismissed_at    timestamptz,
    UNIQUE (rule_id, rule_version, period_key, breach_key)
);
CREATE INDEX IF NOT EXISTS ix_alert_events_user ON app.alert_events (user_id, fired_at DESC);
CREATE INDEX IF NOT EXISTS ix_alert_events_unread ON app.alert_events (user_id) WHERE read_at IS NULL AND dismissed_at IS NULL;
COMMENT ON TABLE app.alert_events IS 'An alert that fired: the in-app notification. One per rule version, window and set of breaching units, so a check that sees the same breach again stays quiet.';
COMMENT ON COLUMN app.alert_events.diagnosis IS 'Why it fired, from the governed driver tree for the KPI (deterministic walk, no LLM): headline, root causes, tree key and parameters. NULL when no tree covers the KPI for the owner''s persona.';

CREATE TABLE IF NOT EXISTS app.alert_deliveries (
    delivery_id     bigint        GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id        uuid          NOT NULL REFERENCES app.alert_events ON DELETE CASCADE,
    channel         varchar(10)   NOT NULL CHECK (channel IN ('email', 'chat')),
    status          varchar(10)   NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'held', 'sent', 'failed', 'skipped')),
    target          text,                                                              -- where it went (address / webhook host)
    attempts        smallint      NOT NULL DEFAULT 0,
    deliver_after   timestamptz   NOT NULL DEFAULT now(),                              -- quiet hours hold it until then
    sent_at         timestamptz,
    error           text,
    created_at      timestamptz   NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_alert_deliveries_due ON app.alert_deliveries (deliver_after) WHERE status IN ('pending', 'held');
COMMENT ON TABLE app.alert_deliveries IS 'Delivery of an alert event outside the app (email, chat webhook): sent, failed (retried), held for quiet hours or skipped (channel not set up).';

CREATE TABLE IF NOT EXISTS app.alert_audit (
    audit_id        bigint        GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rule_id         uuid          NOT NULL,                                            -- no FK: kept after a delete
    user_id         uuid          REFERENCES app.users ON DELETE CASCADE,              -- the rule's owner
    action          varchar(12)   NOT NULL CHECK (action IN ('created', 'edited', 'paused', 'resumed', 'deleted', 'checked')),
    detail          jsonb         NOT NULL DEFAULT '{}',
    actor           uuid          REFERENCES app.users ON DELETE SET NULL,
    created_at      timestamptz   NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_alert_audit_rule ON app.alert_audit (rule_id, created_at DESC);
COMMENT ON TABLE app.alert_audit IS 'Change log of alert rules: who created, edited, paused, resumed, deleted or checked a rule (owner or admin), with the rule as it was.';

-- Notification settings: personal, on the account row (they follow the person into every role)
ALTER TABLE app.user_preferences
    ADD COLUMN IF NOT EXISTS alert_email        boolean      NOT NULL DEFAULT true,
    ADD COLUMN IF NOT EXISTS alert_chat_webhook text         CHECK (alert_chat_webhook IS NULL OR alert_chat_webhook ~ '^https://'),
    ADD COLUMN IF NOT EXISTS quiet_hours_start  smallint     CHECK (quiet_hours_start BETWEEN 0 AND 23),
    ADD COLUMN IF NOT EXISTS quiet_hours_end    smallint     CHECK (quiet_hours_end BETWEEN 0 AND 23);
COMMENT ON COLUMN app.user_preferences.alert_email IS 'Alerts that list email as a channel are emailed to the account''s address.';
COMMENT ON COLUMN app.user_preferences.alert_chat_webhook IS 'Incoming-webhook URL of a chat channel (Slack, Teams, Google Chat) that alerts are posted to; hosts limited by ALERT_WEBHOOK_HOSTS.';
COMMENT ON COLUMN app.user_preferences.quiet_hours_start IS 'Local hour (account timezone) from which email / chat deliveries are held until quiet_hours_end. In-app notifications are never held.';

-- Admin: every rule with its owner, KPI and delivery health
CREATE OR REPLACE VIEW app.v_alert_rules AS
SELECT r.*, u.username, u.display_name, d.kpi_code, d.kpi_name, d.unit AS kpi_unit, d.direction AS kpi_direction,
       COALESCE(acc.username, u.username) AS account_username,
       (SELECT count(*) FROM app.alert_events e WHERE e.rule_id = r.rule_id) AS events,
       (SELECT count(*) FROM app.alert_deliveries dl JOIN app.alert_events e USING (event_id)
         WHERE e.rule_id = r.rule_id AND dl.status = 'failed') AS failed_deliveries
FROM app.alert_rules r
JOIN app.users u ON u.user_id = r.user_id
LEFT JOIN app.users acc ON acc.user_id = u.account_user_id
JOIN app.kpi_definitions d ON d.kpi_id = r.kpi_id;
COMMENT ON VIEW app.v_alert_rules IS 'Alert rules with owner (workspace and account), KPI, events fired and failed deliveries: the admin Alerts tab.';
