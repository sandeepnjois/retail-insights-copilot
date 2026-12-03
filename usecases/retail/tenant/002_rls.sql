-- =====================================================================================
-- Row-level security for agent access to tenant data.
--
-- Agent-generated SQL never runs as the schema owner. It runs as copilot_agent_ro, a
-- least-privilege role (SELECT on tenant only, read-only, statement timeout), and every
-- store-scoped table has an RLS policy keyed on store_id.
--
-- The platform's scope contract (BE/db/tenant/000_platform.sql): app.allowed_scope = the
-- user's store ids (binding.scope.id = store_id), app.access_level = 'STORE' | 'DISTRICT',
-- app.persona = the persona code. The role itself is created by load_tenant_data.py.
-- =====================================================================================

-- Store-scoped fact and dimension tables
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['fact_store_daily','fact_sales_weekly','fact_inventory_weekly','fact_sales_plan','dim_store']
  LOOP
    EXECUTE format('ALTER TABLE tenant.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY store_scope ON tenant.%I FOR SELECT USING (store_id = ANY (tenant.allowed_scope()))', t);
  END LOOP;
END $$;

-- Employees: own stores; district-level staff only for district-level access
ALTER TABLE tenant.dim_employee ENABLE ROW LEVEL SECURITY;
CREATE POLICY store_scope ON tenant.dim_employee FOR SELECT USING (
  store_id = ANY (tenant.allowed_scope())
  OR (store_id IS NULL AND current_setting('app.access_level', true) IN ('DISTRICT','REGION')));

-- dim_product is not store-scoped: no RLS.
-- Grants for the agent role are the platform's (BE/db/tenant/900_knowledge.sql).
