-- =====================================================================================
-- app schema · 002 · KPI semantic layer and persona / user KPI mapping
--
-- kpi_definitions + kpi_thresholds are seeded from data/kpis/kpi_catalog.yaml (the
-- governed source). persona_kpis = default KPI set per persona. user_kpis = the KPIs
-- a user actually sees (seeded from persona, user may pin / reorder / add).
-- =====================================================================================

CREATE TABLE app.kpi_definitions (
    kpi_id               uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            uuid         NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    kpi_code             varchar(12)  NOT NULL,             -- 'SM_01'
    kpi_name             varchar(80)  NOT NULL,
    description          text         NOT NULL,
    formula              text         NOT NULL,
    unit                 varchar(10)  NOT NULL CHECK (unit IN ('percent','usd','bps','count','ratio')),
    direction            varchar(20)  NOT NULL CHECK (direction IN ('higher_is_better','lower_is_better')),
    grain                varchar(80)  NOT NULL,
    evaluate_on          varchar(40)  NOT NULL DEFAULT 'value', -- result column thresholds apply to
    source_tables        text[]       NOT NULL,
    sql_template         text         NOT NULL,             -- per-store result; params :start_date, :end_date
    rollup_sql_template  text         NOT NULL,             -- scope-level aggregate (ratio of sums)
    companion_metrics    jsonb        NOT NULL DEFAULT '{}',
    sop_refs             text[]       NOT NULL DEFAULT '{}',
    owner_persona_id     uuid         REFERENCES app.personas,
    catalog_version      varchar(10)  NOT NULL,
    is_active            boolean      NOT NULL DEFAULT true,
    created_at           timestamptz  NOT NULL DEFAULT now(),
    updated_at           timestamptz  NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, kpi_code)
);
COMMENT ON TABLE app.kpi_definitions IS 'Governed KPI definitions (semantic layer). The assistant should compute KPIs from sql_template rather than inventing formulas.';
CREATE TRIGGER trg_kpi_defs_updated BEFORE UPDATE ON app.kpi_definitions FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();

-- RAG thresholds. store_id NULL = default / district-level threshold.
CREATE TABLE app.kpi_thresholds (
    kpi_id           uuid          NOT NULL REFERENCES app.kpi_definitions ON DELETE CASCADE,
    store_id         varchar(8),
    green_threshold  numeric(12,2) NOT NULL,  -- higher_is_better: value >= green is GREEN; lower_is_better: value <= green
    red_threshold    numeric(12,2) NOT NULL,  -- higher_is_better: value <  red   is RED;   lower_is_better: value >  red
    UNIQUE NULLS NOT DISTINCT (kpi_id, store_id)
);
COMMENT ON TABLE app.kpi_thresholds IS 'Green/red cut-offs per KPI, optionally per store (format-specific targets). Between the two = AMBER.';

-- Default KPI set per persona. 'primary' = the persona's own scorecard;
-- 'driver' = KPIs reviewed to explain primary results (e.g. DM reviews store conversion).
CREATE TABLE app.persona_kpis (
    persona_id     uuid        NOT NULL REFERENCES app.personas ON DELETE CASCADE,
    kpi_id         uuid        NOT NULL REFERENCES app.kpi_definitions ON DELETE CASCADE,
    kpi_role       varchar(10) NOT NULL CHECK (kpi_role IN ('primary','driver')),
    display_order  smallint    NOT NULL,
    PRIMARY KEY (persona_id, kpi_id)
);

-- KPIs per user, per persona the user holds
CREATE TABLE app.user_kpis (
    user_id        uuid        NOT NULL,
    persona_id     uuid        NOT NULL,
    kpi_id         uuid        NOT NULL REFERENCES app.kpi_definitions ON DELETE CASCADE,
    kpi_role       varchar(10) NOT NULL CHECK (kpi_role IN ('primary','driver')),
    display_order  smallint    NOT NULL,
    is_pinned      boolean     NOT NULL DEFAULT false,      -- shown on the home / welcome card
    is_visible     boolean     NOT NULL DEFAULT true,
    source         varchar(20) NOT NULL DEFAULT 'persona_default' CHECK (source IN ('persona_default','user_added','admin_assigned')),
    created_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, persona_id, kpi_id),
    FOREIGN KEY (user_id, persona_id) REFERENCES app.user_personas ON DELETE CASCADE
);
COMMENT ON TABLE app.user_kpis IS 'KPIs a user sees under a given persona. Seeded from persona_kpis; user customisations (pin, hide, reorder, add) are preserved on reseed.';

-- RAG status for a KPI value at a store (falls back to the default threshold)
CREATE OR REPLACE FUNCTION app.kpi_status(p_kpi_id uuid, p_store_id varchar, p_value numeric)
RETURNS text LANGUAGE sql STABLE AS $$
  SELECT CASE
           WHEN p_value IS NULL OR t.green_threshold IS NULL THEN NULL
           WHEN d.direction = 'higher_is_better' THEN
             CASE WHEN p_value >= t.green_threshold THEN 'GREEN'
                  WHEN p_value <  t.red_threshold   THEN 'RED' ELSE 'AMBER' END
           ELSE
             CASE WHEN p_value <= t.green_threshold THEN 'GREEN'
                  WHEN p_value >  t.red_threshold   THEN 'RED' ELSE 'AMBER' END
         END
  FROM app.kpi_definitions d
  LEFT JOIN LATERAL (
         SELECT green_threshold, red_threshold FROM app.kpi_thresholds t
         WHERE t.kpi_id = d.kpi_id AND (t.store_id = p_store_id OR t.store_id IS NULL)
         ORDER BY t.store_id NULLS LAST LIMIT 1) t ON true
  WHERE d.kpi_id = p_kpi_id
$$;
COMMENT ON FUNCTION app.kpi_status IS 'GREEN / AMBER / RED for a KPI value at a store; uses the store-specific threshold when present, else the default. Pass NULL store for district rollups.';

-- What each user sees: KPI x accessible store with resolved targets
CREATE OR REPLACE VIEW app.v_user_kpi_targets AS
SELECT u.username, u.display_name, p.persona_code, d.kpi_code, d.kpi_name, uk.kpi_role,
       uk.display_order, uk.is_pinned, d.unit, d.direction, a.store_id,
       th.green_threshold, th.red_threshold,
       u.user_id, p.persona_id, d.kpi_id
FROM app.user_kpis uk
JOIN app.users u            ON u.user_id = uk.user_id
JOIN app.personas p         ON p.persona_id = uk.persona_id
JOIN app.kpi_definitions d  ON d.kpi_id = uk.kpi_id
JOIN app.user_data_access a ON a.user_id = uk.user_id
LEFT JOIN LATERAL (
       SELECT green_threshold, red_threshold FROM app.kpi_thresholds t
       WHERE t.kpi_id = d.kpi_id AND (t.store_id = a.store_id OR t.store_id IS NULL)
       ORDER BY t.store_id NULLS LAST LIMIT 1) th ON true
WHERE uk.is_visible AND d.is_active;
COMMENT ON VIEW app.v_user_kpi_targets IS 'Resolved KPI targets per user, persona and accessible store.';
