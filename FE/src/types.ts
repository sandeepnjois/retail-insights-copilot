/*
 * Types for everything the API returns: message content blocks (text, tool calls, citations, charts, files,
 * diagnoses), conversations, users and settings, admin rows. Mirrors the backend's JSON; keep it in step when an
 * API response changes.
 */
export type TextBlock = { type: 'text'; text: string }
export type ToolUseBlock = { type: 'tool_use'; id: string; name: string; input: Record<string, unknown> }
export type ToolResultBlock = { type: 'tool_result'; tool_use_id: string; is_error?: boolean; content: unknown }
export type CitationBlock = {
  type: 'citation'
  id?: string
  kind?: 'sql' | 'kpi' | 'kpi_catalog' | 'knowledge' | 'doc' | 'doc_sql' | 'model' | 'diagnosis' | 'driver_segments'
  agent?: string
  title?: string
  cited?: boolean
  reused?: boolean                   // a source from an earlier answer in the chat, cited again without a new query
  tables?: string[]
  sql?: string
  row_count?: number
  scope?: string[]
  doc_id?: string                    // a knowledge document section (S#)
  section?: string | null
  heading_path?: string
  doc_title?: string                 // the knowledge document's title (shown instead of its id)
  excerpt?: string
  version?: string
  // the governed KPI catalog, read directly by the copilot (no agent): definitions, formulas and target bands
  kpis?: { name: string; role?: string; description?: string; formula?: string; unit?: string; direction?: string
           targets?: string }[]
  // uploaded files: doc = a passage (page / slide / section), doc_sql = a query over spreadsheet tables
  upload_id?: string
  filename?: string
  location?: string
  files?: string[]
  result?: { columns: string[]; rows: Record<string, unknown>[]; truncated?: boolean }
  // a verified query (known-good SQL approved by an admin) produced this result, with these parameter values
  verified?: { query_id: string; name: string; version: number }
  params?: Record<string, unknown>
  // a predictive model's estimate (Scenario Analyst): the model, its version, the inputs it ran with, its caveats
  model_key?: string
  model_name?: string
  model_kind?: string
  model_version?: string
  inputs?: Record<string, unknown>
  summary?: Record<string, unknown>
  assumptions?: string[]
  warnings?: string[]
  interval?: number | null
  // a driver-tree diagnosis (Diagnostic Analyst): the walked tree, drawn as a diagram under the answer
  tree?: Diagnosis
  tree_key?: string
  tree_version?: number
  queries?: string[]
  node_id?: string
  dimension?: string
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

// ---- generated files (Report Builder) ----------------------------------------------------------------
export type OutputKind = 'document' | 'deck' | 'spreadsheet' | 'data' | 'infographic' | 'image'
export type OutputFormat = 'docx' | 'pdf' | 'md' | 'pptx' | 'xlsx' | 'csv' | 'png'
export interface GeneratedFile {
  file_id: string
  conversation_id: string | null
  message_id: string | null
  kind: OutputKind
  format: OutputFormat
  title: string
  filename: string
  content_type: string
  size_bytes: number
  source_ids: string[]
  meta: { pages?: number; slides?: number; sheets?: number; rows?: number; sections?: number; width?: number;
          height?: number; ai_generated?: boolean; prompt?: string; unverified_numbers?: string[] }
  created_at: string
  conversation_title?: string | null
}
export type FileBlock = { type: 'file' } & GeneratedFile
export type Block = TextBlock | ToolUseBlock | ToolResultBlock | CitationBlock | ChartBlock | AttachmentBlock | FileBlock
  | AlertBlock

// ---- alerts ------------------------------------------------------------------------------------------
export type AlertCondition = 'above' | 'below' | 'status' | 'rises' | 'falls'
export type AlertCadence = 'daily' | 'weekly' | 'monthly'
export type AlertChannel = 'in_app' | 'email' | 'chat'
export type AlertStatus = 'new' | 'ok' | 'firing' | 'no_data' | 'error'
export interface AlertKpi { kpi_code: string; kpi_name: string; unit: string; direction: string }
/** One unit's value in a check (scope_id '*' = the rollup across the units). */
export interface AlertValue { scope_id: string; name: string; value: number | null; status: string | null; previous?: number | null; change?: number | null }
export interface AlertCheck {
  status: AlertStatus; message: string; period?: { first: number; last: number; text: string }
  values: AlertValue[]; breaches?: AlertValue[]; event_id: string | null; already_notified?: boolean; checked_at?: string
}
/** The fields a person sets (chat tool arguments / the form). */
export interface AlertFields {
  kpi_code: string; condition: AlertCondition; threshold: number | null; change_basis: 'percent' | 'absolute'
  statuses: string[]; scope_ids: string[]; combine: 'each' | 'overall'; window_periods: number; cadence: AlertCadence
  channels: AlertChannel[]; name: string
}
export interface AlertRule extends Omit<AlertFields, 'kpi_code'> {
  rule_id: string; enabled: boolean; version: number; origin: 'chat' | 'form' | 'admin'; request_text: string | null
  kpi: AlertKpi; scope: { id: string; name: string }[]; description: string; persona_code: string
  next_run_at: string; last_run_at: string | null; last_status: AlertStatus; last_result: Partial<AlertCheck>
  last_error: string | null; fired_count: number; last_fired_at: string | null; created_at: string
  check?: AlertCheck | null
}
/** The alert card under a chat answer that created or changed an alert. */
export type AlertBlock = {
  type: 'alert'; action: 'created' | 'edited' | 'paused' | 'resumed' | 'deleted'; rule_id: string; name: string; description: string
  kpi: AlertKpi; scope: { id: string; name: string }[]; condition: AlertCondition; threshold: number | null
  statuses: string[]; cadence: AlertCadence; channels: AlertChannel[]; enabled: boolean; window_periods: number
  check: AlertCheck | null
}
export interface AlertDiagnosis {
  tree_key: string; tree_name?: string; headline: string; for?: string
  root_causes: { node_id: string; label: string; share_of_root?: number; confidence?: string; path_text?: string }[]
}
/** A notification: an alert that fired. */
export interface AlertEvent {
  event_id: string; rule_id: string; rule_name: string; kpi_code: string; kpi_name: string; period_key: string
  title: string; message: string; breaches: (AlertValue & { text: string })[]; diagnosis: AlertDiagnosis | null
  detail: { period?: { text: string } }; conversation_id: string | null; fired_at: string; read_at: string | null
  deliveries?: { channel: string; status: string; error: string | null }[]; question?: string
}
export interface AlertOptions {
  kpis: (AlertKpi & { description: string; mine: boolean })[]
  scope_items: { id: string; name: string }[]
  cadences: { value: AlertCadence; label: string }[]
  channels: Record<AlertChannel, { available: boolean; reason?: string }>
  default_channels: AlertChannel[]
  words: { unit: string; units: string; group: string; period: string; periods: string }
  max_alerts: number
}
export interface AdminAlertRow extends Omit<AlertRule, 'kpi' | 'scope' | 'last_result' | 'check'> {
  user_id: string; username: string; display_name: string; account_username: string; kpi_code: string; kpi_name: string
  unit: string; events: number; failed_deliveries: number
}
export interface AdminAlerts {
  alerts: AdminAlertRow[]
  stats: { days: number; events: number; deliveries: Record<string, Record<string, number>> }
  scheduler: { enabled: boolean; tick_seconds: number; run_hour: number
               heartbeat: { started_at: number; ticks: number; last: Record<string, number | string> & { at: number } | null } | null }
  channels: { email: { available: boolean; from: string | null; host: string | null }; chat: { available: boolean; hosts: string[] } }
}
export interface AdminAlertDetail extends AlertRule {
  owner: { username: string; display_name: string; timezone: string }
  events: (Omit<AlertEvent, 'deliveries'> & { deliveries: { channel: string; status: string; target: string | null; attempts: number; error: string | null; sent_at: string | null }[] })[]
  audit: { action: string; detail: Record<string, unknown>; created_at: string; actor: string | null }[]
}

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

/** A chat model the user can pick for a message (GET /api/me/models); `default` is LLM_MODEL_ID. */
export interface ChatModel { id: string; label: string; group: string; default: boolean }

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

/** One unit of a user's data scope (what a unit is comes from the use-case pack: its words in usecase.ts). */
export interface ScopeItem {
  id: string; name: string; group_id: string | null; group_name: string | null; attrs: Record<string, unknown>
}

export interface Me {
  user_id: string
  username: string
  display_name: string
  email: string
  default_persona: string
  personas: { persona_code: string; display_name: string }[]
  access_level: string
  scope: ScopeItem[]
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
  default_profile?: string | null      // Settings > Start-up: opened after sign-in instead of the picker
  tour?: TourState                     // the guided-tour prompt, per account
}

/** The guided-tour prompt: offered on the first few role entries (any role) until the tour is taken. */
export interface TourState { prompts: number; taken: boolean; offer: boolean }

/** A profile tile: a seeded persona user people can try (in their own private workspace). */
export interface Profile {
  profile: string; display_name: string; persona_code: string; persona_name: string; persona_description: string
  data_scope_level: string; scope_group: string | null; scope: ScopeItem[]
}

export interface AuthOptions {
  signup_open: boolean; credits_per_day: number; usd_per_credit: number
  google_origins: string[]          // where "Continue with Google" works (empty = not set up)
}
export interface NewAccount { display_name: string; email: string; password: string; timezone: string }

/** A row of the admin Users tab (also feeds the user filter). */
export interface AccountRow {
  username: string; display_name: string; email: string
  persona_code: string | null; persona_name: string | null; persona_description: string | null
  data_scope_level: string | null; scope_group: string | null; scope_ids: string[]; scope: ScopeItem[]
  created_via: 'seed' | 'signup' | 'admin' | 'profile' | 'google'; created_at: string; last_login_at: string | null
  timezone: string; can_sign_in: boolean; sign_in_methods: ('password' | 'google')[]; roles: string[]; credits_used_today: number; credits_limit: number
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
  knowledge_refs: string[]
  kpi_role: 'primary' | 'driver'
  is_pinned: boolean
  targets: { scope_id: string | null; green: number; red: number }[]
}

export interface KpiCard {
  kpi_code: string
  name: string
  unit: string
  value: number | null
  status: 'GREEN' | 'AMBER' | 'RED' | null
  by_scope: { scope_id: string; value: number; status: string | null }[]
}

export interface Step {
  id: string
  parent_id?: string
  agent: string
  kind: 'delegate' | 'tool_call' | 'lookup'   // lookup: the copilot read a catalog directly (no agent)
  label: string
  status: 'running' | 'done' | 'error'
  detail?: string
  tool?: string
  tool_title?: string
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
             doc_id?: string; section?: string; tables?: string[]; scope?: string[] }[]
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
  scope?: { username: string; persona: string; scope: string[] }
}

// -- predictive model registry (admin: forecasts and what-if models hosted outside the copilot) ----------------
export type ModelKind = 'forecast' | 'simulation' | 'other'
export type ModelProtocol = 'ric-model/v1' | 'mlflow-invocations'
export type SchemaProperty = {
  type?: string | string[]; description?: string; enum?: unknown[]; minimum?: number; maximum?: number; default?: unknown
}
export type InputSchema = { type?: string; properties?: Record<string, SchemaProperty>; required?: string[] }
export type ModelRow = {
  model_id: string
  model_key: string
  name: string
  description: string
  kind: ModelKind
  protocol: ModelProtocol
  endpoint_url: string
  auth_secret_ref: string | null
  timeout_ms: number
  input_schema: InputSchema
  scope_input: string | null
  examples: string[]
  model_version: string | null
  enabled: boolean
  health_status: 'unknown' | 'ok' | 'error'
  health_checked_at: string | null
  health_latency_ms: number | null
  health_error: string | null
  created_at: string
  updated_at: string
  personas: string[]
  runs?: number
  answers?: number
  errors?: number
  avg_ms?: number | null
  thumbs_up?: number
  thumbs_down?: number
  last_used_at?: string | null
}
export type ModelDescriptor = {
  training?: { data?: string; period?: string; fitted_at?: string; metrics?: Record<string, unknown> }
  limitations?: string[]
  outputs?: { columns?: { name: string; type?: string; description?: string }[] }
}
export type ModelEvent = { action: string; detail: Record<string, unknown>; created_at: string; actor: string | null }
export type ModelRun = {
  message_id: string; input: { model_key?: string; inputs?: Record<string, unknown>; purpose?: string }
  status: string; duration_ms: number | null; error_message: string | null; created_at: string
  username: string | null; persona_code: string | null; question: string | null; feedback_rating: number | null
}
export type ModelDetail = ModelRow & { descriptor: ModelDescriptor | null; events: ModelEvent[]; recent_runs: ModelRun[] }
export type ModelRegistryList = {
  items: ModelRow[]; personas: { persona_code: string; display_name: string }[]
  protocols: ModelProtocol[]; kinds: ModelKind[]; secret_refs: string[]
}
export type ModelEndpoint = { endpoint_url: string; protocol: ModelProtocol; auth_secret_ref?: string | null; timeout_ms?: number }
export type DiscoveredModel = {
  model_key: string; name: string; description: string; kind: ModelKind; input_schema: InputSchema
  scope_input: string | null; examples: string[]; model_version: string | null; endpoint_url: string
  training?: ModelDescriptor['training']; limitations: string[]; registered_id: string | null
}
export type ModelRegistration = ModelEndpoint & {
  model_key?: string; name?: string; description?: string; kind?: ModelKind; examples?: string[]
  input_schema?: InputSchema; scope_input?: string | null; personas: string[]; enabled: boolean
}
export type ModelPatch = Partial<Pick<ModelRow, 'name' | 'description' | 'kind' | 'examples' | 'endpoint_url' |
  'auth_secret_ref' | 'timeout_ms' | 'input_schema' | 'scope_input'>>
export type ModelHealth = { status: 'ok' | 'error'; latency_ms?: number; version?: string | null; error?: string | null }
export type ModelTestResult = {
  inputs: Record<string, unknown>; version: string; title: string; columns: string[]; rows: Record<string, unknown>[]
  summary: Record<string, unknown>; assumptions: string[]; warnings: string[]; interval: number | null
  truncated: boolean; duration_ms: number
}

// ---- KPI driver trees (diagnostics) ----------------------------------------------------------------------------
export type DriverRelation = 'root' | 'multiplicative' | 'additive' | 'mix' | 'rate' | 'influence'
export type DriverStatus = 'focus' | 'root_cause' | 'driver' | 'offset' | 'minor' | 'stable' | 'not_checked' | 'blueprint'
export type DriverUnit = 'currency' | 'count' | 'percent' | 'decimal' | 'hours'
export interface Hotspot { dimension: string; label: string; segment: string; share: number; within?: Hotspot }
export interface SegmentItem {
  segment: string; value?: number | null; baseline?: number | null; delta?: number | null; contribution: number
  share?: number | null; share_of_movement?: number | null; weight?: number | null; baseline_weight?: number | null; other?: boolean
}
export interface Breakdown {
  dimension: string; label: string; filters: string[][]; total_change: number; segment_count: number
  best_share: number | null; items: SegmentItem[]
}
export interface DiagnosisNode {
  id: string; parent: string | null; relation: DriverRelation; op: string; depth: number; label: string
  description?: string; unit: DriverUnit; direction: 'higher_is_better' | 'lower_is_better'; kpi?: string | null
  guidance?: string; knowledge_refs?: string[]; effect?: 'positive' | 'negative' | null; parent_unit?: DriverUnit
  value?: number | null; baseline?: number | null; delta?: number | null; pct_change?: number | null
  contribution?: number | null; share?: number | null; share_of_root?: number | null; corr?: number | null
  material?: boolean; adverse?: boolean; status: DriverStatus; role?: 'explains' | 'offsetting'
  hotspot?: Hotspot | null; segments?: Breakdown[]; segments_by?: string[]; residual?: number | null
}
export interface RootCause {
  node_id: string; label: string; role: 'explains' | 'offsetting'; path: string[]; path_text: string
  share_of_root: number | null; hotspot: Hotspot | null; confidence: 'high' | 'medium' | 'low'
  evidence: 'identity' | 'influence'; knowledge_refs: string[]
}
export interface BaselineComparison {
  baseline: 'previous' | 'rest' | 'peers'; label: string; value: number | null; baseline_value: number | null
  delta: number | null; pct_change: number | null; material: boolean; direction: 'up' | 'down' | 'flat'; used: boolean
}
export interface Diagnosis {
  tree: { key: string; name: string; version: number }
  start_node: string
  period: { focus: { periods: number[]; scope: string[]; label: string }
            baseline: { kind: string; periods: number[][]; scope: string[]; label: string }; note: string }
  plan: { value: number | null; actual: number | null; attainment_pct: number | null; gap: number | null } | null
  headline: string
  root_causes: RootCause[]
  offsets: { node_id: string; label: string }[]
  nodes: DiagnosisNode[]
  comparisons?: BaselineComparison[]
  baseline_scaled?: boolean
}
export interface DriverTreeRow {
  tree_id: string; tree_key: string; name: string; description: string; kpi_codes: string[]; version: number
  origin: 'seed' | 'admin'; enabled: boolean; personas: string[]; created_at: string; updated_at: string
  runs?: number | null; answers?: number | null; errors?: number | null; avg_ms?: number | null
  thumbs_up?: number | null; thumbs_down?: number | null; last_used_at?: string | null
}
export interface DriverTreeList { trees: DriverTreeRow[]; personas: { persona_code: string; display_name: string }[] }
export interface DriverTreeDetail extends DriverTreeRow {
  definition: Record<string, unknown>
  yaml: string
  outline: DiagnosisNode[]
  events: { action: string; detail: Record<string, unknown>; created_at: string; actor: string | null }[]
  recent_runs: { message_id: string | null; input: Record<string, unknown>; status: string; duration_ms: number | null
                 created_at: string; username: string | null; persona_code: string | null; question: string | null
                 feedback_rating: number | null }[]
}
export interface TreeValidation { ok: boolean; problems: string[]; outline: DiagnosisNode[]; tree_key: string | null }

/** A use case this deployment serves (the landing page's use-case picker). */
export interface UseCase {
  key: string
  label: string                     // e.g. the domain, as people name it
  name: string                      // the assistant's name for it
  organization: string
  description: string
  domain: string
  data_period: string
  active: boolean
}

/** The public home page (GET /api/about): all wording comes from the use-case profile and the persona seed. */
export interface About {
  usecase: UseCase
  headline: string
  summary: string
  benefits: { title: string; text: string }[]
  capabilities: { key: string; name: string; description: string; example: string }[]
  roles: { name: string; description: string }[]
  knowledge_name: string
}

/** The role guide: what the signed-in persona can see, ask and do (GET /api/me/guide). */
export interface RoleGuide {
  usecase: UseCase
  persona: { code: string; name: string; description: string; review_cadence: string; tips: string[] }
  scope: { label: string; unit: string; items: { id: string; name: string }[] }
  data_period: string
  calendar: string
  data_topics: string
  knowledge: { name: string; short: string }
  starter_questions: string[]
  capabilities: { key: string; name: string; description: string; skills: { name: string; description: string }[];
                  examples: string[] }[]
  documents: { id: string; title: string; version?: string; effective_date?: string; owner?: string;
               applies_to: string[]; related_kpis: string[]; sections: { section: string; title: string }[] }[]
  tables: { name: string; description: string; scoped: boolean;
            columns: { name: string; type: string; description: string }[] }[]
  models: { name: string; kind: string; description: string }[]
  trees: { name: string; kpis: string[]; description: string }[]
  out_of_scope: string
}

export interface GuideDocument {
  id: string; title: string; version?: string; effective_date?: string; owner?: string
  sections: { section: string; title?: string; content: string }[]
}

export interface TablePreview { table: string; columns: string[]; rows: Record<string, unknown>[]; limit: number }

