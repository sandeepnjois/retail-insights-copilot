-- =====================================================================================
-- app schema · 015 · KPI driver trees (diagnosis blueprints)
--
-- A driver tree is a governed blueprint of how a KPI is diagnosed: how it breaks down into drivers, which levers
-- influence each driver, which dimensions to segment by, when a move is material, and the analyst's guidance.
-- The Diagnostic Analyst walks it the same way every time a "why" question comes in.
--
--   driver_trees ─< driver_tree_personas   which personas the Diagnostic Analyst may use the tree for
--        └──────< driver_tree_events       who added / edited / enabled / disabled it, and when
--
-- Definitions are seeded from data/driver_trees/*.yaml (origin 'seed'; reloading updates them while no admin has
-- edited them) and editable on the admin screen (origin 'admin' after an edit; the seed never overwrites those).
-- Each diagnosis is a `diagnose` row in app.tool_calls (input.tree_key).
-- =====================================================================================

CREATE TABLE app.driver_trees (
    tree_id      uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid          NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    tree_key     varchar(60)   NOT NULL CHECK (tree_key ~ '^[a-z][a-z0-9_]{1,59}$'),
    name         varchar(160)  NOT NULL,
    description  text          NOT NULL DEFAULT '',
    kpi_codes    text[]        NOT NULL DEFAULT '{}',
    definition   jsonb         NOT NULL,
    version      integer       NOT NULL DEFAULT 1,
    origin       varchar(10)   NOT NULL DEFAULT 'seed' CHECK (origin IN ('seed', 'admin')),
    enabled      boolean       NOT NULL DEFAULT false,
    updated_by   uuid          REFERENCES app.users ON DELETE SET NULL,
    created_at   timestamptz   NOT NULL DEFAULT now(),
    updated_at   timestamptz   NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, tree_key)
);
CREATE TRIGGER trg_driver_trees_updated BEFORE UPDATE ON app.driver_trees FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();
COMMENT ON TABLE app.driver_trees IS 'KPI driver trees: governed diagnosis blueprints walked by the Diagnostic Analyst for why-questions. Admin-managed; read by the diagnostics MCP server on every call.';
COMMENT ON COLUMN app.driver_trees.definition IS 'The validated tree (diagnostics/tree.py DriverTree): sources, policy, nodes with measures, decomposition, influence drivers, segments, materiality, guidance and SOP references.';
COMMENT ON COLUMN app.driver_trees.origin IS 'seed = loaded from data/driver_trees (reloads update it); admin = edited on the admin screen (the seed leaves it alone).';
COMMENT ON COLUMN app.driver_trees.enabled IS 'Only enabled trees are offered to agents.';

CREATE TABLE app.driver_tree_personas (
    tree_id     uuid  NOT NULL REFERENCES app.driver_trees ON DELETE CASCADE,
    persona_id  uuid  NOT NULL REFERENCES app.personas ON DELETE CASCADE,
    PRIMARY KEY (tree_id, persona_id)
);
COMMENT ON TABLE app.driver_tree_personas IS 'Which personas may use a driver tree. No rows = offered to nobody.';

CREATE TABLE app.driver_tree_events (
    event_id    bigint        GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tree_id     uuid          NOT NULL REFERENCES app.driver_trees ON DELETE CASCADE,
    action      varchar(20)   NOT NULL CHECK (action IN ('seeded', 'reseeded', 'edited', 'enabled', 'disabled', 'personas')),
    detail      jsonb         NOT NULL DEFAULT '{}',
    actor       uuid          REFERENCES app.users ON DELETE SET NULL,
    created_at  timestamptz   NOT NULL DEFAULT now()
);
CREATE INDEX ix_driver_tree_events_tree ON app.driver_tree_events (tree_id, created_at DESC);
COMMENT ON TABLE app.driver_tree_events IS 'Change log of the driver trees: seeding, edits (with the version), enable/disable and persona grants.';

CREATE INDEX ix_tool_calls_tree ON app.tool_calls ((input->>'tree_key')) WHERE tool_name = 'diagnose';

CREATE VIEW app.v_driver_tree_usage AS
SELECT t.tree_id,
       count(tc.tool_call_id)                                       AS runs,
       count(DISTINCT tc.message_id)                                AS answers,
       count(tc.tool_call_id) FILTER (WHERE tc.status <> 'success') AS errors,
       round(avg(tc.duration_ms) FILTER (WHERE tc.status = 'success'))::int AS avg_ms,
       count(DISTINCT tc.message_id) FILTER (WHERE f.rating = 1)    AS thumbs_up,
       count(DISTINCT tc.message_id) FILTER (WHERE f.rating = -1)   AS thumbs_down,
       max(tc.created_at)                                           AS last_used_at
FROM app.driver_trees t
LEFT JOIN app.tool_calls tc ON tc.tool_name = 'diagnose' AND tc.input->>'tree_key' = t.tree_key
LEFT JOIN app.message_feedback f ON f.message_id = tc.message_id
GROUP BY t.tree_id;
COMMENT ON VIEW app.v_driver_tree_usage IS 'Per driver tree: diagnoses run, answers they fed, errors, latency and the 👍/👎 those answers got.';
