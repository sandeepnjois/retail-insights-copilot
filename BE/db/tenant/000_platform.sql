-- =====================================================================================
-- Tenant schema, platform part (applied first): the schema itself and the scope contract.
--
-- The `tenant` schema holds the client's data. Its tables and RLS policies come from the
-- active use-case pack (usecases/<name>/tenant/*.sql, listed in binding.tenant.ddl);
-- this file and 900_knowledge.sql are the platform's own and are the same for every pack.
--
-- Scope contract. Agent-generated SQL runs as copilot_agent_ro inside a READ ONLY
-- transaction in which the platform sets, from app.user_data_access (never from the LLM):
--     app.allowed_scope  comma list of the user's scope unit ids (binding.scope.id)
--     app.access_level   the persona's data scope level (opaque to the platform)
--     app.persona        the persona code
-- Pack policies filter their unit column with  <col> = ANY (tenant.allowed_scope()).
-- No setting -> no rows (secure by default). The owner (loaders) bypasses RLS.
-- =====================================================================================

DROP SCHEMA IF EXISTS tenant CASCADE;
CREATE SCHEMA tenant;

CREATE OR REPLACE FUNCTION tenant.allowed_scope() RETURNS text[]
LANGUAGE sql STABLE AS $$
  SELECT string_to_array(NULLIF(current_setting('app.allowed_scope', true), ''), ',')
$$;
COMMENT ON FUNCTION tenant.allowed_scope IS 'Scope unit ids the current agent session may read (from SET LOCAL app.allowed_scope).';
