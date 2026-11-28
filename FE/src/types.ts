export type TextBlock = { type: 'text'; text: string }
export type ToolUseBlock = { type: 'tool_use'; id: string; name: string; input: Record<string, unknown> }
export type ToolResultBlock = { type: 'tool_result'; tool_use_id: string; is_error?: boolean; content: unknown }
export type CitationBlock = {
  type: 'citation'
  id?: string
  kind?: 'sql' | 'kpi' | 'sop'
  agent?: string
  title?: string
  cited?: boolean
  tables?: string[]
  sql?: string
  row_count?: number
  scope?: string[]
  sop_id?: string
  section?: string | null
  heading_path?: string
  excerpt?: string
  version?: string
  result?: { columns: string[]; rows: Record<string, unknown>[]; truncated?: boolean }
  // legacy demo-seed shape
  source?: string
  quote?: string
}
export type ChartBlock = {
  type: 'chart'
  id: string
  format?: 'vega-lite'
  agent?: string
  title: string
  description?: string
  spec?: Record<string, unknown>      // Vega-Lite v6, authored by the Visualization Designer agent
  source_ids?: string[]               // data sources whose rows are attached at render time
}
export type Block = TextBlock | ToolUseBlock | ToolResultBlock | CitationBlock | ChartBlock

export interface Message {
  message_id: string
  parent_message_id: string | null
  role: 'user' | 'assistant' | 'system'
  content: Block[]
  status: 'pending' | 'streaming' | 'complete' | 'error' | 'cancelled'
  model?: string | null
  created_at: string
  depth?: number
  sibling_index?: number
  sibling_count?: number
  latency_ms?: number | null
  input_tokens?: number | null
  output_tokens?: number | null
  metadata?: Record<string, unknown>
}

export interface Conversation {
  conversation_id: string
  title: string | null
  persona_code: string
  is_pinned: boolean
  created_at: string
  last_message_at: string | null
}

export interface Store { store_id: string; store_name: string; store_format: string; city: string }

export interface Me {
  user_id: string
  username: string
  display_name: string
  email: string
  default_persona: string
  personas: { persona_code: string; display_name: string }[]
  access_level: string
  stores: Store[]
  pinned_kpis: { kpi_code: string; kpi_name: string; unit: string }[]
  suggestions: string[]
}

export interface DevUser {
  username: string
  display_name: string
  persona_code: string
  persona_name: string
  persona_description: string
  data_scope_level: 'STORE' | 'DISTRICT' | string
  district_id: string | null
  stores: string[]
  store_details: Store[]
  kpis: string[]
}

export interface KpiDef {
  kpi_code: string
  kpi_name: string
  description: string
  formula: string
  unit: 'percent' | 'usd' | 'bps' | 'count' | 'ratio'
  direction: 'higher_is_better' | 'lower_is_better'
  grain: string
  source_tables: string[]
  sop_refs: string[]
  kpi_role: 'primary' | 'driver'
  is_pinned: boolean
  targets: { store_id: string | null; green: number; red: number }[]
}

export interface KpiCard {
  kpi_code: string
  name: string
  unit: string
  value: number | null
  status: 'GREEN' | 'AMBER' | 'RED' | null
  by_store: { store_id: string; value: number; status: string | null }[]
}

export interface Step {
  id: string
  parent_id?: string
  agent: string
  kind: 'delegate' | 'tool_call'
  label: string
  status: 'running' | 'done' | 'error'
  detail?: string
  tool?: string
  target?: string
  source_ids?: string[]
  row_count?: number | null
  duration_ms?: number
}

export interface ToolCallAudit {
  agent_name: string
  tool_name: string
  tool_use_id: string
  input: Record<string, unknown>
  status: string
  sql_text: string | null
  row_count: number | null
  data_scope: string[]
  duration_ms: number | null
  error_message: string | null
}
