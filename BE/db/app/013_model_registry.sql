-- =====================================================================================
-- app schema · 013 · Predictive model registry (forecasts and what-if scenarios)
--
-- Models are deployed and hosted outside the copilot (a model-serving platform, a container, a partner
-- API). The copilot only holds their *registration*: where the endpoint is, which API contract it speaks,
-- its input schema, which personas may use it, and whether it is switched on. Admins manage this on the
-- governance screen; the `models` MCP server reads it on every call, so a change applies immediately.
--
--   models ─< model_personas   which personas the Scenario Analyst may run the model for
--      └───< model_events      who registered / changed / enabled / disabled it, and when
--
-- No secrets are stored: `auth_secret_ref` names an environment variable (MODEL_*) of the copilot's
-- services that holds the bearer token. Each run is a run_model row in app.tool_calls (input.model_key).
-- =====================================================================================

CREATE TABLE app.models (
    model_id           uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          uuid          NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    model_key          varchar(60)   NOT NULL CHECK (model_key ~ '^[a-z0-9][a-z0-9_-]*$'),
    name               varchar(120)  NOT NULL,
    description        text          NOT NULL DEFAULT '',
    kind               varchar(20)   NOT NULL CHECK (kind IN ('forecast', 'simulation', 'other')),
    protocol           varchar(30)   NOT NULL DEFAULT 'ric-model/v1'
                                     CHECK (protocol IN ('ric-model/v1', 'mlflow-invocations')),
    endpoint_url       text          NOT NULL CHECK (endpoint_url ~ '^https?://'),
    auth_secret_ref    varchar(80)   CHECK (auth_secret_ref ~ '^MODEL_[A-Z0-9_]+$'),
    timeout_ms         integer       NOT NULL DEFAULT 20000 CHECK (timeout_ms BETWEEN 1000 AND 120000),
    input_schema       jsonb         NOT NULL DEFAULT '{}',
    scope_input        varchar(60),
    examples           text[]        NOT NULL DEFAULT '{}',
    descriptor         jsonb,
    model_version      varchar(60),
    enabled            boolean       NOT NULL DEFAULT false,
    health_status      varchar(10)   NOT NULL DEFAULT 'unknown' CHECK (health_status IN ('unknown', 'ok', 'error')),
    health_checked_at  timestamptz,
    health_latency_ms  integer,
    health_error       text,
    created_by         uuid          REFERENCES app.users ON DELETE SET NULL,
    created_at         timestamptz   NOT NULL DEFAULT now(),
    updated_at         timestamptz   NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, model_key),
    CHECK (NOT enabled OR input_schema <> '{}'::jsonb)
);
CREATE TRIGGER trg_models_updated BEFORE UPDATE ON app.models FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();
COMMENT ON TABLE app.models IS 'Registered predictive models (forecasts, what-if simulations) hosted outside the copilot and called over an HTTP contract. Admin-managed; read by the models MCP server on every call.';
COMMENT ON COLUMN app.models.model_key IS 'Stable slug agents use to run the model (run_model(model_key, inputs)).';
COMMENT ON COLUMN app.models.protocol IS 'API contract of the endpoint: ric-model/v1 (descriptor + /health + /predict, docs/model-contract.md) or mlflow-invocations (MLflow / Databricks model serving: POST /invocations).';
COMMENT ON COLUMN app.models.auth_secret_ref IS 'Name of the environment variable (MODEL_*) holding the endpoint''s bearer token. Never the token itself.';
COMMENT ON COLUMN app.models.input_schema IS 'JSON Schema of the model inputs (from the descriptor, or entered by the admin). Every call is validated against it before it leaves the copilot.';
COMMENT ON COLUMN app.models.scope_input IS 'The input carrying the data scope (e.g. store_ids). The copilot fills it with the user''s stores, and refuses values outside them.';
COMMENT ON COLUMN app.models.descriptor IS 'The model card last fetched from the endpoint (ric-model/v1): training data and period, fit metrics, limitations, outputs.';
COMMENT ON COLUMN app.models.enabled IS 'Only enabled models are offered to agents. Requires an input schema.';

CREATE TABLE app.model_personas (
    model_id    uuid  NOT NULL REFERENCES app.models ON DELETE CASCADE,
    persona_id  uuid  NOT NULL REFERENCES app.personas ON DELETE CASCADE,
    PRIMARY KEY (model_id, persona_id)
);
COMMENT ON TABLE app.model_personas IS 'Which personas may use a model. No rows = offered to nobody (an explicit grant is required).';

CREATE TABLE app.model_events (
    event_id    bigint        GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model_id    uuid          NOT NULL REFERENCES app.models ON DELETE CASCADE,
    action      varchar(20)   NOT NULL CHECK (action IN ('registered', 'updated', 'enabled', 'disabled',
                                                        'personas', 'refreshed', 'version_changed')),
    detail      jsonb         NOT NULL DEFAULT '{}',
    actor       uuid          REFERENCES app.users ON DELETE SET NULL,
    created_at  timestamptz   NOT NULL DEFAULT now()
);
CREATE INDEX ix_model_events_model ON app.model_events (model_id, created_at DESC);
COMMENT ON TABLE app.model_events IS 'Change log of the model registry: registrations, edits, enable/disable, persona grants, contract refreshes and version changes reported by the endpoint.';

-- Each run of a model is a run_model row in app.tool_calls (input.model_key)
CREATE INDEX ix_tool_calls_model ON app.tool_calls ((input->>'model_key')) WHERE tool_name = 'run_model';

CREATE VIEW app.v_model_usage AS
SELECT m.model_id,
       count(tc.tool_call_id)                                       AS runs,
       count(DISTINCT tc.message_id)                                AS answers,
       count(tc.tool_call_id) FILTER (WHERE tc.status <> 'success') AS errors,
       round(avg(tc.duration_ms) FILTER (WHERE tc.status = 'success'))::int AS avg_ms,
       count(DISTINCT tc.message_id) FILTER (WHERE f.rating = 1)    AS thumbs_up,
       count(DISTINCT tc.message_id) FILTER (WHERE f.rating = -1)   AS thumbs_down,
       max(tc.created_at)                                           AS last_used_at
FROM app.models m
LEFT JOIN app.tool_calls tc ON tc.tool_name = 'run_model' AND tc.input->>'model_key' = m.model_key
LEFT JOIN app.message_feedback f ON f.message_id = tc.message_id
GROUP BY m.model_id;
COMMENT ON VIEW app.v_model_usage IS 'Per registered model: runs by agents, answers they fed, errors, latency and the 👍/👎 those answers got.';
