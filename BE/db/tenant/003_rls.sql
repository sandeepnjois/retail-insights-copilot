-- =====================================================================================
-- Row-level security for agent access to tenant data.
--
-- Agent-generated SQL never runs as the schema owner. It runs as copilot_agent_ro, a
-- least-privilege role (SELECT on tenant only, read-only, statement timeout), and every
-- store-scoped table has an RLS policy keyed on store_id.
--
-- The MCP server resolves a user's stores from app.user_data_access (never from the LLM),
-- then, inside a READ ONLY transaction, runs:
--     SET LOCAL app.allowed_stores = 'S101';   SET LOCAL app.access_level = 'STORE';
--     SET LOCAL app.persona = 'store_manager';
-- No setting -> no rows (secure by default). The owner (loaders) bypasses RLS.
-- The role itself is created by load_tenant_data.py (password from .env).
-- =====================================================================================

CREATE OR REPLACE FUNCTION tenant.allowed_stores() RETURNS text[]
LANGUAGE sql STABLE AS $$
  SELECT string_to_array(NULLIF(current_setting('app.allowed_stores', true), ''), ',')
$$;
COMMENT ON FUNCTION tenant.allowed_stores IS 'Store ids the current agent session may read (from SET LOCAL app.allowed_stores).';

-- Store-scoped fact and dimension tables
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['fact_store_daily','fact_sales_weekly','fact_inventory_weekly','fact_sales_plan','dim_store']
  LOOP
    EXECUTE format('ALTER TABLE tenant.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY store_scope ON tenant.%I FOR SELECT USING (store_id = ANY (tenant.allowed_stores()))', t);
  END LOOP;
END $$;

-- Employees: own stores; district-level staff only for district-level access
ALTER TABLE tenant.dim_employee ENABLE ROW LEVEL SECURITY;
CREATE POLICY store_scope ON tenant.dim_employee FOR SELECT USING (
  store_id = ANY (tenant.allowed_stores())
  OR (store_id IS NULL AND current_setting('app.access_level', true) IN ('DISTRICT','REGION')));

-- SOPs: only documents readable by the caller's persona
ALTER TABLE tenant.sop_chunks ENABLE ROW LEVEL SECURITY;
CREATE POLICY persona_scope ON tenant.sop_chunks FOR SELECT USING (
  current_setting('app.persona', true) = ANY (readable_by));
ALTER TABLE tenant.sop_documents ENABLE ROW LEVEL SECURITY;
CREATE POLICY persona_scope ON tenant.sop_documents FOR SELECT USING (
  current_setting('app.persona', true) = ANY (readable_by));

-- dim_product is not store-scoped: no RLS.

-- Grants for the agent role (re-applied on every tenant reload)
GRANT USAGE ON SCHEMA tenant TO copilot_agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA tenant TO copilot_agent_ro;
GRANT EXECUTE ON FUNCTION tenant.allowed_stores() TO copilot_agent_ro;
