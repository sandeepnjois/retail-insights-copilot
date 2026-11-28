-- =====================================================================================
-- app schema · 004 · Multi-agent trace
-- tool_calls now records which agent performed the call (copilot orchestrator, or an
-- A2A specialist agent) and the A2A task it belonged to.
-- =====================================================================================

ALTER TABLE app.tool_calls
  ADD COLUMN agent_name  varchar(40) NOT NULL DEFAULT 'copilot',
  ADD COLUMN a2a_task_id varchar(64);

COMMENT ON COLUMN app.tool_calls.agent_name IS 'copilot (orchestrator) | data_analyst | sop_advisor';
COMMENT ON COLUMN app.tool_calls.a2a_task_id IS 'A2A task id when the call was made by a remote specialist agent.';
CREATE INDEX ix_tool_calls_agent ON app.tool_calls (agent_name, created_at);
