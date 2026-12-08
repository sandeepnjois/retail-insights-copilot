import type {
  About, AccountRow, AdminAlertDetail, AdminAlerts, AlertEvent, AlertFields, AlertOptions, AlertRule, AlertCheck, ChatModel,
  AdminFilters, AnswerCacheStats, AuthOptions, CheckResult, Conversation, Credits, Diagnosis, DiscoveredModel,
  DriverTreeDetail, DriverTreeList, GeneratedFile, GuideDocument, RoleGuide, TablePreview, TreeValidation, UseCase,
  KpiCard, KpiDef, Me, Message, ModelDetail, ModelEndpoint, ModelHealth, ModelPatch, ModelRegistration, ModelRegistryList,
  ModelTestResult, NewAccount,
  Profile, QueryFields, TourState, TemplateCheck, ToolCallAudit, TurnDetail, TurnRow, Upload, UsageOverview, VerifiedQuery,
  VerifiedQueryRow, VerifiedStats, VerifiedStatus, Whoami,
} from './types'
import type { Vocabulary } from './complete'

// Auth is an HttpOnly session cookie set by /api/auth/login or /signup; the browser sends it on every
// same-origin request, so nothing here handles credentials. A 401 means the session ended: the app listens
// for this event and shows the sign-in page.
export const UNAUTHORIZED = 'ric:unauthorized'
const signedOut = (status: number) => { if (status === 401) window.dispatchEvent(new Event(UNAUTHORIZED)) }

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) },
  })
  if (!res.ok) {
    let detail = res.statusText
    try { detail = (await res.json()).detail ?? detail } catch { /* not json */ }
    if (!path.startsWith('/auth/')) signedOut(res.status)
    throw new ApiError(res.status, detail)
  }
  return (res.status === 204 ? undefined : await res.json()) as T
}

export const authApi = {
  options: () => req<AuthOptions>('/auth/options'),
  /** Public: the home page content, shown before sign-in. */
  about: () => req<About>('/about'),
  whoami: () => req<Whoami>('/auth/whoami'),
  login: (login: string, password: string) =>
    req<Whoami>('/auth/login', { method: 'POST', body: JSON.stringify({ login, password }) }),
  signup: (body: NewAccount & { invite_code: string }) =>
    req<Whoami>('/auth/signup', { method: 'POST', body: JSON.stringify(body) }),
  logout: () => req<void>('/auth/logout', { method: 'POST' }),
  /** The guided-tour prompt was offered on this role entry ("shown") or the tour was started ("taken"). */
  tour: (event: 'shown' | 'taken') => req<TourState>('/auth/tour', { method: 'POST', body: JSON.stringify({ event }) }),
  /** Begin "Continue with Google": returns Google's consent URL; the invite code is needed only for a new account. */
  googleStart: (body: { origin: string; invite_code: string; timezone: string }) =>
    req<{ url: string }>('/auth/google/start', { method: 'POST', body: JSON.stringify(body) }),
  profiles: () => req<Profile[]>('/auth/profiles'),
  /** Use a profile (the account's own workspace for it), or null to go back to choosing. */
  useProfile: (profile: string | null) =>
    req<Whoami>('/auth/profile', { method: 'POST', body: JSON.stringify({ profile }) }),
}

export const api = {
  me: () => req<Me>('/me'),
  agents: () => req<Record<string, string>>('/agents'),
  credits: () => req<Credits>('/me/credits'),
  /** Sign-in: the API builds this user's session context (prompt variables) in Redis and returns /me. */
  startSession: () => req<Me>('/session', { method: 'POST', body: '{}' }),
  kpis: () => req<KpiCard[]>('/me/kpis'),
  kpiDefinitions: () => req<KpiDef[]>('/me/kpi-definitions'),
  usecases: () => req<UseCase[]>('/usecases'),
  guide: () => req<RoleGuide>('/me/guide'),
  guideDocument: (id: string) => req<GuideDocument>(`/me/guide/docs/${encodeURIComponent(id)}`),
  guideData: (table: string) => req<TablePreview>(`/me/guide/data/${encodeURIComponent(table)}`),
  autocomplete: () => req<Vocabulary>('/me/autocomplete'),
  /** The chat models the user can pick per message (composer drop-down); the default first. */
  chatModels: () => req<{ models: ChatModel[]; default: string }>('/me/models'),
  conversations: (cursor?: string | null, limit = 20, pinned?: boolean) =>
    req<{ items: Conversation[]; next_cursor: string | null }>(
      `/conversations?limit=${limit}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}` +
      `${pinned === undefined ? '' : `&pinned=${pinned}`}`),
  pinConversation: (id: string, is_pinned: boolean) =>
    req(`/conversations/${id}`, { method: 'PATCH', body: JSON.stringify({ is_pinned }) }),
  createConversation: () => req<Conversation>('/conversations', { method: 'POST', body: '{}' }),
  renameConversation: (id: string, title: string) =>
    req(`/conversations/${id}`, { method: 'PATCH', body: JSON.stringify({ title }) }),
  deleteConversation: (id: string) => req<void>(`/conversations/${id}`, { method: 'DELETE' }),
  // Stop the reply being generated: the turn's stream then ends with `turn.cancelled` (the partial answer, saved)
  stopTurn: (id: string) => req<{ stopping: boolean }>(`/conversations/${id}/stop`, { method: 'POST', body: '{}' }),
  // Steer the reply being generated: the note changes or narrows the request; the stream says `steer.applied` once
  // the copilot has taken it (a note that arrives after the answer is written is not applied)
  steerTurn: (id: string, content: string) =>
    req<{ steering: boolean }>(`/conversations/${id}/steer`, { method: 'POST', body: JSON.stringify({ content }) }),
  messages: (id: string, before?: number | null, limit = 20) =>
    req<{ items: Message[]; has_more: boolean; next_before: number | null }>(
      `/conversations/${id}/messages?limit=${limit}${before != null ? `&before=${before}` : ''}`),
  feedback: (messageId: string, rating: 1 | -1) =>
    req<void>(`/messages/${messageId}/feedback`, { method: 'POST', body: JSON.stringify({ rating }) }),
  toolCalls: (messageId: string) => req<ToolCallAudit[]>(`/messages/${messageId}/tool-calls`),
  // user uploads (library + files attached to a chat)
  uploads: () => req<Upload[]>('/uploads'),
  upload: (id: string) => req<Upload>(`/uploads/${id}`),
  deleteUpload: (id: string) => req<void>(`/uploads/${id}`, { method: 'DELETE' }),
  conversationUploads: (cid: string) => req<Upload[]>(`/conversations/${cid}/uploads`),
  // files the copilot created (Report Builder)
  outputs: () => req<GeneratedFile[]>('/outputs'),
  deleteOutput: (id: string) => req<void>(`/outputs/${id}`, { method: 'DELETE' }),
}

/** Alerts: the person's alert rules and notifications (alerts that fired). */
export const alertsApi = {
  list: () => req<{ alerts: AlertRule[]; unread: number }>('/alerts'),
  options: () => req<AlertOptions>('/alerts/options'),
  create: (f: AlertFields) => req<AlertRule>('/alerts', { method: 'POST', body: JSON.stringify(f) }),
  edit: (id: string, patch: Partial<AlertFields> & { enabled?: boolean }) =>
    req<AlertRule>(`/alerts/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  remove: (id: string) => req<void>(`/alerts/${id}`, { method: 'DELETE' }),
  check: (id: string) => req<AlertRule & { check: AlertCheck }>(`/alerts/${id}/check`, { method: 'POST', body: '{}' }),
  unread: () => req<{ count: number }>('/alerts/unread'),
  events: (opts: { unread?: boolean; ruleId?: string; limit?: number } = {}) =>
    req<AlertEvent[]>(`/alerts/events?limit=${opts.limit ?? 50}${opts.unread ? '&unread=true' : ''}${opts.ruleId ? `&rule_id=${opts.ruleId}` : ''}`),
  event: (id: string) => req<AlertEvent>(`/alerts/events/${id}`),
  markRead: (eventIds: string[] | null, read = true) =>
    req<{ updated: number; unread: number }>('/alerts/events/read', { method: 'POST', body: JSON.stringify({ event_ids: eventIds, read }) }),
  dismiss: (id: string) => req<void>(`/alerts/events/${id}/dismiss`, { method: 'POST', body: '{}' }),
  linkConversation: (eventId: string, conversationId: string) =>
    req<void>(`/alerts/events/${eventId}/conversation`, { method: 'POST', body: JSON.stringify({ conversation_id: conversationId }) }),
  /** Settings > Notifications: send a test alert by email or to the chat webhook. */
  test: (channel: 'email' | 'chat') =>
    req<{ sent_to: string }>('/me/settings/test-notification', { method: 'POST', body: JSON.stringify({ channel }) }),
}

/** Upload one file (multipart) with progress. The server saves it and processes it in the background. */
export function uploadFile(file: File, onProgress?: (fraction: number) => void): { done: Promise<Upload>; abort: () => void } {
  const xhr = new XMLHttpRequest()
  const done = new Promise<Upload>((resolve, reject) => {
    xhr.open('POST', '/api/uploads')
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress?.(e.loaded / e.total) }
    xhr.onload = () => {
      let body: any = null
      try { body = JSON.parse(xhr.responseText) } catch { /* not json */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as Upload)
      else reject(new ApiError(xhr.status, body?.detail ?? (xhr.status === 413 ? 'File is too large.' : 'Upload failed.')))
    }
    xhr.onerror = () => reject(new ApiError(0, 'Upload failed: network error.'))
    xhr.onabort = () => reject(new ApiError(0, 'Upload cancelled.'))
    const form = new FormData()
    form.append('file', file, file.name)
    xhr.send(form)
  })
  return { done, abort: () => xhr.abort() }
}

/** Download the original file and hand the blob to the browser (keeps the file name). */
export async function downloadUpload(u: Pick<Upload, 'upload_id' | 'filename'>): Promise<void> {
  const res = await fetch(`/api/uploads/${u.upload_id}/content`)
  if (!res.ok) throw new ApiError(res.status, 'Download failed')
  const url = URL.createObjectURL(await res.blob())
  const a = Object.assign(document.createElement('a'), { href: url, download: u.filename })
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** A generated file's URL: `inline` previews an image in the page instead of downloading it. */
export const outputUrl = (fileId: string, inline = false) => `/api/outputs/${fileId}/content${inline ? '?inline=1' : ''}`

/** Download a file the copilot created (keeps the file name). */
export async function downloadOutput(f: Pick<GeneratedFile, 'file_id' | 'filename'>): Promise<void> {
  const res = await fetch(outputUrl(f.file_id))
  if (!res.ok) throw new ApiError(res.status, res.status === 404 ? 'This file was deleted.' : 'Download failed')
  const url = URL.createObjectURL(await res.blob())
  const a = Object.assign(document.createElement('a'), { href: url, download: f.filename })
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const filterQuery = (f: Partial<AdminFilters>, extra: Record<string, string | number | null | undefined> = {}) => {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries({ ...f, ...extra })) if (v !== '' && v != null) q.set(k, String(v))
  const s = q.toString()
  return s ? `?${s}` : ''
}

/** Governance screen (platform_admin role). */
export const adminApi = {
  users: () => req<AccountRow[]>('/admin/users'),
  addUser: (body: NewAccount) => req<{ username: string }>('/admin/users', { method: 'POST', body: JSON.stringify(body) }),
  setPassword: (username: string, password: string) =>
    req<void>(`/admin/users/${encodeURIComponent(username)}/password`, { method: 'POST', body: JSON.stringify({ password }) }),
  setCreditLimit: (username: string, daily_credit_limit: number | null) =>
    req<void>(`/admin/users/${encodeURIComponent(username)}`, { method: 'PATCH', body: JSON.stringify({ daily_credit_limit }) }),
  overview: (f: Partial<AdminFilters>) => req<UsageOverview>(`/admin/overview${filterQuery(f)}`),
  turns: (f: Partial<AdminFilters>, cursor?: string | null, limit = 50) =>
    req<{ items: TurnRow[]; next_cursor: string | null }>(`/admin/turns${filterQuery(f, { cursor, limit })}`),
  turn: (messageId: string) => req<TurnDetail>(`/admin/turns/${messageId}`),
  answerCache: () => req<AnswerCacheStats>('/admin/answer-cache'),
  flushAnswerCache: () => req<{ flushed: number }>('/admin/answer-cache/flush', { method: 'POST', body: '{}' }),
  // verified queries: the review queue
  verifiedQueries: (status?: VerifiedStatus | '') =>
    req<{ items: VerifiedQueryRow[]; stats: VerifiedStats; personas: { persona_code: string; display_name: string }[] }>(
      `/admin/verified-queries${status ? `?status=${status}` : ''}`),
  verifiedQuery: (id: string) => req<VerifiedQuery>(`/admin/verified-queries/${id}`),
  flagQuery: (tool_call_id: string) =>
    req<{ query_id: string; created: boolean }>('/admin/verified-queries/candidates', { method: 'POST', body: JSON.stringify({ tool_call_id }) }),
  importLiked: () => req<{ created: number }>('/admin/verified-queries/import', { method: 'POST', body: '{}' }),
  saveQuery: (id: string, f: QueryFields) =>
    req<{ check: TemplateCheck }>(`/admin/verified-queries/${id}`, { method: 'PUT', body: JSON.stringify(f) }),
  checkQuery: (id: string, f: QueryFields, values: Record<string, unknown>, run = true) =>
    req<CheckResult>(`/admin/verified-queries/${id}/check`, { method: 'POST', body: JSON.stringify({ ...f, values, run }) }),
  draftQuery: (id: string) =>
    req<{ draft: Omit<QueryFields, 'personas'>; check: TemplateCheck }>(`/admin/verified-queries/${id}/draft`, { method: 'POST', body: '{}' }),
  approveQuery: (id: string, f: QueryFields, note: string) =>
    req<{ version: number }>(`/admin/verified-queries/${id}/approve`, { method: 'POST', body: JSON.stringify({ ...f, note: note || null }) }),
  setQueryStatus: (id: string, status: 'rejected' | 'retired' | 'candidate', note = '') =>
    req<void>(`/admin/verified-queries/${id}/status`, { method: 'POST', body: JSON.stringify({ status, note: note || null }) }),
  // predictive model registry: forecasts and what-if models hosted elsewhere, called over their API contract
  models: () => req<ModelRegistryList>('/admin/models'),
  model: (id: string) => req<ModelDetail>(`/admin/models/${id}`),
  discoverModels: (ep: ModelEndpoint) =>
    req<{ models: DiscoveredModel[]; errors?: string[]; note?: string; health?: ModelHealth }>('/admin/models/discover', { method: 'POST', body: JSON.stringify(ep) }),
  registerModel: (body: ModelRegistration) =>
    req<{ model_id: string; health: ModelHealth; enabled: boolean }>('/admin/models', { method: 'POST', body: JSON.stringify(body) }),
  editModel: (id: string, patch: ModelPatch) => req<{ updated: string[] }>(`/admin/models/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  refreshModel: (id: string) =>
    req<{ version: string | null; previous_version: string | null; schema_changed: boolean }>(`/admin/models/${id}/refresh`, { method: 'POST', body: '{}' }),
  checkModel: (id: string) => req<ModelHealth>(`/admin/models/${id}/health`, { method: 'POST', body: '{}' }),
  setModelEnabled: (id: string, enabled: boolean) =>
    req<{ enabled: boolean }>(`/admin/models/${id}/enabled`, { method: 'POST', body: JSON.stringify({ enabled }) }),
  setModelPersonas: (id: string, personas: string[]) =>
    req<{ personas: string[] }>(`/admin/models/${id}/personas`, { method: 'PUT', body: JSON.stringify({ personas }) }),
  testModel: (id: string, inputs: Record<string, unknown>, scope_ids: string[]) =>
    req<ModelTestResult>(`/admin/models/${id}/test`, { method: 'POST', body: JSON.stringify({ inputs, scope_ids }) }),
  deleteModel: (id: string) => req<void>(`/admin/models/${id}`, { method: 'DELETE' }),
  // KPI driver trees: governed diagnosis blueprints walked by the Diagnostic Analyst
  driverTrees: () => req<DriverTreeList>('/admin/driver-trees'),
  driverTree: (id: string) => req<DriverTreeDetail>(`/admin/driver-trees/${id}`),
  validateTree: (yaml: string) => req<TreeValidation>('/admin/driver-trees/validate', { method: 'POST', body: JSON.stringify({ yaml }) }),
  saveTree: (id: string, yaml: string) =>
    req<{ version: number }>(`/admin/driver-trees/${id}/definition`, { method: 'PUT', body: JSON.stringify({ yaml }) }),
  setTreeEnabled: (id: string, enabled: boolean) =>
    req<{ enabled: boolean }>(`/admin/driver-trees/${id}/enabled`, { method: 'POST', body: JSON.stringify({ enabled }) }),
  setTreePersonas: (id: string, personas: string[]) =>
    req<{ personas: string[] }>(`/admin/driver-trees/${id}/personas`, { method: 'PUT', body: JSON.stringify({ personas }) }),
  testTree: (id: string, body: { focus_first: number; focus_last: number; baseline: string; scope_ids: string[] }) =>
    req<Diagnosis>(`/admin/driver-trees/${id}/test`, { method: 'POST', body: JSON.stringify(body) }),
  // alerts: everyone's alert rules, the scheduler and the delivery channels
  alerts: () => req<AdminAlerts>('/admin/alerts'),
  alert: (id: string) => req<AdminAlertDetail>(`/admin/alerts/${id}`),
  setAlertEnabled: (id: string, enabled: boolean) =>
    req<AlertRule>(`/admin/alerts/${id}`, { method: 'PATCH', body: JSON.stringify({ enabled }) }),
  deleteAlert: (id: string) => req<void>(`/admin/alerts/${id}`, { method: 'DELETE' }),
  checkAlert: (id: string) => req<AlertCheck>(`/admin/alerts/${id}/check`, { method: 'POST', body: '{}' }),
  runAlerts: () => req<Record<string, number>>('/admin/alerts/run', { method: 'POST', body: '{}' }),
}

/** Speech -> text: upload a recording, get the transcript. */
export async function transcribe(audio: Blob): Promise<string> {
  const form = new FormData()
  form.append('audio', audio, 'speech.wav')
  const res = await fetch('/api/voice/transcribe', { method: 'POST', body: form })
  if (!res.ok) { signedOut(res.status); throw new ApiError(res.status, (await res.json().catch(() => ({}))).detail ?? 'Transcription failed') }
  return (await res.json()).text as string
}

/** Text -> speech for one part of an assistant message. */
export async function speakPart(messageId: string, part: number): Promise<{ audio: Blob; parts: number }> {
  const res = await fetch('/api/voice/speak', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message_id: messageId, part }),
  })
  if (!res.ok) throw new ApiError(res.status, 'Speech failed')
  return { audio: await res.blob(), parts: Number(res.headers.get('X-Voice-Parts') ?? '1') }
}

/** Text -> speech for one on-screen sentence of an assistant message (server verifies it belongs to it). */
export async function speakText(messageId: string, text: string): Promise<Blob> {
  const res = await fetch('/api/voice/speak', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message_id: messageId, text }),
  })
  if (!res.ok) throw new ApiError(res.status, 'Speech failed')
  return res.blob()
}

export type TurnEvent =
  | 'turn.started' | 'agent.step' | 'steer.applied' | 'chart' | 'diagnosis' | 'file' | 'answer.delta' | 'answer.reset'
  | 'answer.completed' | 'turn.cancelled'
  | 'suggestions' | 'conversation.title' | 'credits' | 'alert' | 'error' | 'done'

/** POST a message and consume the Server-Sent Events stream of the turn. */
export async function streamTurn(
  conversationId: string,
  content: string,
  onEvent: (event: TurnEvent, data: any) => void,
  signal?: AbortSignal,
  attachmentIds: string[] = [],
  // parentMessageId: answer again from that point (a sibling); cache: 'refresh' answers anew instead of reusing
  // model: the chat model for this turn (one of api.chatModels(); omitted = the default)
  opts: { parentMessageId?: string | null; cache?: 'use' | 'refresh' | 'off'; model?: string | null } = {},
): Promise<void> {
  const res = await fetch(`/api/conversations/${conversationId}/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ content, attachment_ids: attachmentIds, cache: opts.cache ?? 'use',
                           ...(opts.parentMessageId ? { parent_message_id: opts.parentMessageId } : {}),
                           ...(opts.model ? { model: opts.model } : {}) }),
    signal,
  })
  if (!res.ok || !res.body) {
    let detail = res.statusText
    try { detail = (await res.json()).detail ?? detail } catch { /* not json */ }
    signedOut(res.status)
    throw new ApiError(res.status, detail)
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    let sep: number
    while ((sep = buffer.indexOf('\n\n')) >= 0) {
      const frame = buffer.slice(0, sep)
      buffer = buffer.slice(sep + 2)
      let event = ''
      const data: string[] = []
      for (const line of frame.split('\n')) {
        if (line.startsWith(':')) continue            // comment / heartbeat
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) data.push(line.slice(5).trim())
      }
      if (event) onEvent(event as TurnEvent, data.length ? JSON.parse(data.join('\n')) : {})
    }
  }
}

// Display names of the chat models (filled when the composer loads them), for the model shown under an answer
const modelLabels: Record<string, string> = {}
export function rememberModelLabels(models: ChatModel[]): void {
  for (const m of models) modelLabels[m.id] = m.label
}
export function modelLabel(id: string): string {
  return modelLabels[id] ?? id.replace(/^[^/]+\//, '')
}
