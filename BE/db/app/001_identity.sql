-- =====================================================================================
-- app schema · 001 · Identity, personas and data entitlements
--
-- The app schema holds data owned by the *application*, as opposed to the `tenant`
-- schema, which holds the client's operational data. It is never dropped by the tenant
-- loader. Migrations are additive and applied once (tracked in app.schema_migrations).
-- =====================================================================================

CREATE SCHEMA IF NOT EXISTS app;
COMMENT ON SCHEMA app IS 'Application data: tenants, users, personas, KPI mappings, data entitlements and chat history.';

-- Shared trigger: maintain updated_at
CREATE OR REPLACE FUNCTION app.touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END $$;

-- -------------------------------------------------------------------------------------
-- Tenants: one row per client organisation; points at the schema holding its data
-- -------------------------------------------------------------------------------------
CREATE TABLE app.tenants (
    tenant_id     uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_code   varchar(40)  NOT NULL UNIQUE,
    tenant_name   varchar(120) NOT NULL,
    data_schema   name         NOT NULL,                 -- e.g. 'tenant'
    is_active     boolean      NOT NULL DEFAULT true,
    created_at    timestamptz  NOT NULL DEFAULT now(),
    updated_at    timestamptz  NOT NULL DEFAULT now()
);
COMMENT ON TABLE app.tenants IS 'Client organisations. data_schema names the Postgres schema holding that tenant''s operational data.';
CREATE TRIGGER trg_tenants_updated BEFORE UPDATE ON app.tenants FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();

-- -------------------------------------------------------------------------------------
-- Personas: a role the assistant serves, with its own scope, KPIs and system prompt
-- -------------------------------------------------------------------------------------
CREATE TABLE app.personas (
    persona_id             uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id              uuid         NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    persona_code           varchar(40)  NOT NULL,           -- 'store_manager'
    display_name           varchar(80)  NOT NULL,
    description            text         NOT NULL,
    data_scope_level       varchar(12)  NOT NULL CHECK (data_scope_level IN ('STORE','DISTRICT','REGION','ENTERPRISE')),
    review_cadence         text,
    system_prompt          text         NOT NULL,           -- template; rendered + snapshotted per conversation
    system_prompt_version  integer      NOT NULL DEFAULT 1,
    is_active              boolean      NOT NULL DEFAULT true,
    created_at             timestamptz  NOT NULL DEFAULT now(),
    updated_at             timestamptz  NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, persona_code)
);
COMMENT ON TABLE app.personas IS 'Business personas (store manager, district manager). Drives default KPIs, data scope level and the assistant system prompt.';
COMMENT ON COLUMN app.personas.system_prompt IS 'Template with {placeholders}. Rendered at conversation start and stored as that conversation''s root system message, so later prompt edits never rewrite history.';
CREATE TRIGGER trg_personas_updated BEFORE UPDATE ON app.personas FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();

-- -------------------------------------------------------------------------------------
-- Users
-- -------------------------------------------------------------------------------------
CREATE TABLE app.users (
    user_id        uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      uuid         NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    username       varchar(60)  NOT NULL,
    email          varchar(254) NOT NULL,
    display_name   varchar(120) NOT NULL,
    employee_id    varchar(10),                              -- soft ref -> <tenant data_schema>.dim_employee
    timezone       varchar(50)  NOT NULL DEFAULT 'America/Los_Angeles',
    locale         varchar(10)  NOT NULL DEFAULT 'en-US',
    is_active      boolean      NOT NULL DEFAULT true,
    last_login_at  timestamptz,
    created_at     timestamptz  NOT NULL DEFAULT now(),
    updated_at     timestamptz  NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, username)
);
CREATE UNIQUE INDEX ux_users_email ON app.users (tenant_id, lower(email));
COMMENT ON TABLE app.users IS 'Application users. employee_id links to the tenant HR record; it is a soft reference because tenant data is reloaded independently.';
CREATE TRIGGER trg_users_updated BEFORE UPDATE ON app.users FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();

-- User <-> persona (many-to-many; exactly one default per user)
CREATE TABLE app.user_personas (
    user_id      uuid        NOT NULL REFERENCES app.users ON DELETE CASCADE,
    persona_id   uuid        NOT NULL REFERENCES app.personas ON DELETE CASCADE,
    is_default   boolean     NOT NULL DEFAULT false,
    assigned_at  timestamptz NOT NULL DEFAULT now(),
    assigned_by  varchar(60) NOT NULL DEFAULT 'system',
    PRIMARY KEY (user_id, persona_id)
);
CREATE UNIQUE INDEX ux_user_personas_default ON app.user_personas (user_id) WHERE is_default;
COMMENT ON TABLE app.user_personas IS 'Which personas a user may act as. A user picks one per conversation; is_default selects it for new chats.';

-- Data entitlements: the source of truth for row-level security on tenant data
CREATE TABLE app.user_data_access (
    user_id       uuid        NOT NULL REFERENCES app.users ON DELETE CASCADE,
    store_id      varchar(8)  NOT NULL,                     -- soft ref -> <tenant>.dim_store
    district_id   varchar(8)  NOT NULL,
    access_level  varchar(10) NOT NULL CHECK (access_level IN ('STORE','DISTRICT','REGION')),
    valid_from    date        NOT NULL DEFAULT DATE '2000-01-01',
    valid_to      date,
    granted_at    timestamptz NOT NULL DEFAULT now(),
    granted_by    varchar(60) NOT NULL DEFAULT 'system',
    PRIMARY KEY (user_id, store_id),
    CHECK (valid_to IS NULL OR valid_to >= valid_from)
);
COMMENT ON TABLE app.user_data_access IS 'One row per store a user may see. RLS policies on tenant tables will filter store_id against this table.';

-- Personalisation (ChatGPT "custom instructions" equivalent)
CREATE TABLE app.user_preferences (
    user_id              uuid        PRIMARY KEY REFERENCES app.users ON DELETE CASCADE,
    custom_instructions  text,                               -- appended to the system prompt
    response_style       varchar(20) NOT NULL DEFAULT 'balanced' CHECK (response_style IN ('concise','balanced','detailed')),
    preferred_model      varchar(60),
    show_sql             boolean     NOT NULL DEFAULT false, -- reveal generated SQL in answers
    updated_at           timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_user_prefs_updated BEFORE UPDATE ON app.user_preferences FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();
