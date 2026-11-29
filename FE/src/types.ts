export type TextBlock = { type: 'text'; text: string }
export type ToolUseBlock = { type: 'tool_use'; id: string; name: string; input: Record<string, unknown> }
export type ToolResultBlock = { type: 'tool_result'; tool_use_id: string; is_error?: boolean; content: unknown }
export type CitationBlock = {
  type: 'citation'
  id?: string
  kind?: 'sql' | 'kpi' | 'sop' | 'doc' | 'doc_sql'
  agent?: string
  title?: string
  cited?: boolean
  reused?: boolean                   // a source from an earlier answer in the chat, cited again without a new query
  tables?: string[]
  sql?: string
  row_count?: number
  scope?: string[]
  sop_id?: string
  section?: string | null
  heading_path?: string
  excerpt?: string
  version?: string
  // uploaded files: doc = a passage (page / slide / section), doc_sql = a query over spreadsheet tables
  upload_id?: string
  filename?: string
  location?: string
  files?: string[]
  result?: { columns: string[]; rows: Record<string, unknown>[]; truncated?: boolean }
  // a verified query (known-good SQL approved by an admin) produced this result, with these parameter values
  verified?: { query_id: string; name: string; version: number }
  params?: Record<string, unknown>
  // legacy demo-seed shape
  source?: string
  quote?: string
}
export type ChartBlock = {
  type: 'chart'
  id: string
  format?: 'vega-lite' | 'table'
  agent?: string
  title: string
  description?: string
  spec?: Record<string, unknown> | null   // Vega-Lite v6 by the Visualization Designer; null = table-only card
  default_view?: 'table' | 'chart'       // chosen by the Visualization Designer
  source_ids?: string[]               // data sources whose rows are attached at render time
}
export type AttachmentBlock = { type: 'attachment'; upload_id: string; filename: string; doc_kind: DocKind; size_bytes: number }
export type Block = TextBlock | ToolUseBlock | ToolResultBlock | CitationBlock | ChartBlock | AttachmentBlock

// ---- user uploads ----------------------------------------------------------------------------------
export type DocKind = 'pdf' | 'slides' | 'spreadsheet' | 'document' | 'text'
export interface Upload {
  upload_id: string
  filename: string
  file_ext: string
  content_type: string
  doc_kind: DocKind
  size_bytes: number
  status: 'processing' | 'ready' | 'failed'
  error: string | null
  page_count: number | null
  chunk_count: number | null
  tables: { name: string; sheet: string; row_count: number; columns: { name: string; type: string }[] }[]
  summary: string | null
  metadata: { warnings?: string[] }
  created_at: string
  processed_at: string | null
  attached_at?: string
  conversations?: { conversation_id: string; title: string | null; attached_at: string }[]
}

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
  file_count?: number            // files attached to the chat (sidebar paperclip)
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
  credits: Credits
}

/** Today's allowance: every LLM call is priced and charged; it refills at the user's midnight (resets_at). */
export interface Credits {
  limit_credits: number
  used_credits: number
  remaining_credits: number
  used_usd: number
  limit_usd: number
  usd_per_credit: number
  resets_at: string
  unlimited: boolean
  exhausted: boolean
}

/** The signed-in account; `acting` = the profile it is using (null = choosing one, or a seeded user acting as itself). */
export interface Whoami {
  username: string; display_name: string; email: string; roles: string[]; has_persona: boolean
  acting: { profile: string; profile_name: string; persona_code: string; persona_name: string } | null
}

/** A profile tile: a seeded persona user people can try (in their own private workspace). */
export interface Profile {
  profile: string; display_name: string; persona_code: string; persona_name: string; persona_description: string
  data_scope_level: string; district_id: string | null; stores: string[]
  store_details: { store_id: string; store_name: string; city: string; district_name: string }[]
}

export interface AuthOptions { signup_open: boolean; credits_per_day: number; usd_per_credit: number }
export interface NewAccount { display_name: string; email: string; password: string; timezone: string }

/** A row of the admin Users tab (also feeds the user filter). */
export interface AccountRow {
  username: string; display_name: string; email: string
  persona_code: string | null; persona_name: string | null; persona_description: string | null
  data_scope_level: string | null; district_id: string | null; stores: string[]; store_details: Store[]
  created_via: 'seed' | 'signup' | 'admin' | 'profile'; created_at: string; last_login_at: string | null
  timezone: string; can_sign_in: boolean; roles: string[]; credits_used_today: number; credits_limit: number
  profiles_used: string[]
  unlimited: boolean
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

// ---- admin / governance -------------------------------------------------------------------
export interface AdminUser { username: string; display_name: string; roles: string[] }

export type TurnOnly = '' | 'errors' | 'negative' | 'tool_errors' | 'traced'
export interface AdminFilters { from: string; to: string; user: string; persona: string; only: TurnOnly }

export interface UsageTotals {
  turns: number; conversations: number; users: number
  avg_latency_ms: number | null; p50_latency_ms: number | null; p95_latency_ms: number | null
  errors: number; turns_with_tool_errors: number; thumbs_up: number; thumbs_down: number
  input_tokens: number; output_tokens: number; tool_calls: number; tool_errors: number; traced: number
  cache_hits: number
  first_at: string | null; last_at: string | null
}
/** message.metadata.cache: this answer was reused from the answer cache. */
export interface CacheMeta { entry_id: string; source_message_id: string; cached_at: string; similarity: number; question: string }
export interface AnswerCacheStats { live: number; total: number; hits: number; enabled: boolean; ttl_hours: number; min_similarity: number }
export interface UsageDay { day: string; persona_code: string; persona_name: string; turns: number; errors: number; avg_latency_ms: number | null }
export interface UsageUser {
  username: string; display_name: string; persona_code: string; persona_name: string
  turns: number; conversations: number; errors: number; turns_with_tool_errors: number
  avg_latency_ms: number | null; thumbs_up: number; thumbs_down: number; tokens: number; last_at: string
}
export interface UsageTool { agent_name: string; tool_name: string; calls: number; errors: number; avg_ms: number | null; p95_ms: number | null; avg_rows: number | null }
export interface UsageOverview {
  totals: UsageTotals; by_day: UsageDay[]; by_user: UsageUser[]; by_tool: UsageTool[]
  tracing: { enabled: boolean; experiment_url: string | null }
}

export interface TurnRow {
  message_id: string; conversation_id: string; conversation_title: string | null; conversation_status: string
  username: string; display_name: string; persona_code: string; persona_name: string
  question: string; asked_at: string; completed_at: string | null; status: string; model: string | null
  stop_reason: string | null; latency_ms: number | null; input_tokens: number | null; output_tokens: number | null
  agents: string[]; llm_calls: number; trace_id: string | null; feedback_rating: -1 | 1 | null
  feedback_comment: string | null; tool_calls: number; tool_errors: number; mlflow_url?: string | null
}

export interface TraceSpan {
  span_id: string; parent_id: string | null; name: string; type: string; service: string | null; model: string | null
  start_ms: number; duration_ms: number; status: string; status_message: string | null
  inputs: unknown; outputs: unknown
  token_usage: { input_tokens?: number; output_tokens?: number; total_tokens?: number } | null
  attributes: Record<string, unknown>; events: { name: string; attributes: Record<string, unknown> }[]
}
export interface Trace {
  trace_id: string; state: string; request_time: number; duration_ms: number | null
  tags: Record<string, string>; services: string[]
  token_usage: { input_tokens: number; output_tokens: number; total_tokens: number; llm_calls: number }
  assessments: { name: string; value: unknown; source: string | null; rationale: string | null }[]
  spans: TraceSpan[]; mlflow_url: string | null
}
export interface AuditCall {
  tool_call_id: string; tool_use_id: string; agent_name: string; tool_name: string; a2a_task_id: string | null
  input: Record<string, unknown>; output: unknown; status: string; sql_text: string | null; row_count: number | null
  data_scope: string[]; duration_ms: number | null; error_message: string | null; created_at: string
  verified_query_id: string | null; verified_status: VerifiedStatus | null   // already in the verified-query queue
}
export interface TurnDetail extends TurnRow {
  answer: string
  error: { type?: string; message?: string } | null
  sources: { id: string; kind?: string; agent?: string; title?: string; cited?: boolean; sql?: string; row_count?: number
             sop_id?: string; section?: string; tables?: string[]; scope?: string[] }[]
  charts: { id: string; title: string; format: string }[]
  audit: AuditCall[]
  trace: Trace | null
  trace_status: 'ok' | 'pending' | 'untraced' | 'tracing_off' | 'unavailable'
  trace_error?: string
  mlflow_session_url?: string | null
}

// ---- verified queries (admin review queue) ---------------------------------------------------------
export type VerifiedStatus = 'candidate' | 'approved' | 'rejected' | 'retired'
export type ParamType = 'text' | 'integer' | 'number' | 'date' | 'text_list'
export interface QueryParam { name: string; type: ParamType; description: string; default: unknown }
export interface VerifiedQueryRow {
  query_id: string
  status: VerifiedStatus
  name: string | null
  description: string | null
  questions: string[]
  original_question: string | null
  tables: string[]
  version: number
  personas: string[]
  created_at: string
  updated_at: string
  reviewed_at: string | null
  reviewed_by_name: string | null
  upvotes: number; flags: number; last_evidence_at: string | null
  uses: number; answers: number; thumbs_up: number; thumbs_down: number; errors: number; last_used_at: string | null
}
export interface VerifiedStats {
  counts: Record<VerifiedStatus, number>
  days: number; data_turns: number; verified_turns: number; hit_rate: number | null
  verified_thumbs_up: number; verified_thumbs_down: number
}
export interface VerifiedQuery extends VerifiedQueryRow {
  sql_template: string
  parameters: QueryParam[]
  original_sql: string
  review_note: string | null
  sources: {
    origin: 'feedback' | 'admin'; created_at: string; message_id: string; conversation_id: string; added_by: string | null
    username: string; display_name: string; persona_name: string; persona_code: string; data_scope: string[] | null
    tool_call_id: string | null; question: string | null
  }[]
  recent_uses: {
    message_id: string; created_at: string; status: string; parameters: Record<string, unknown> | null; row_count: number | null
    error_message: string | null; data_scope: string[]; username: string; display_name: string; rating: 1 | -1 | null
  }[]
  scope: { username: string; persona_code: string; data_scope: string[] | null } | null
}
export interface QueryFields {
  name: string; description: string; questions: string[]; sql_template: string; parameters: QueryParam[]; personas: string[]
}
export interface TemplateCheck { ok: boolean; errors: string[]; warnings: string[]; tables: string[]; placeholders: string[] }
export interface CheckResult {
  check: TemplateCheck
  run_error?: string
  sql?: string
  values?: Record<string, unknown>
  columns?: string[]
  rows?: Record<string, unknown>[]
  truncated?: boolean
  duration_ms?: number
  scope?: { username: string; persona: string; stores: string[] }
}
