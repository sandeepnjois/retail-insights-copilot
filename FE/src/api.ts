import type {
  AdminFilters, AdminUser, Conversation, DevUser, KpiCard, KpiDef, Me, Message, ToolCallAudit, TurnDetail, TurnRow,
  UsageOverview,
} from './types'

// Dev "session": the persona the user entered as on the landing page (stand-in for real SSO).
const SESSION_KEY = 'ric.session'
let currentUser = localStorage.getItem(SESSION_KEY) ?? ''

export const getUser = () => currentUser
export function setUser(username: string) {
  currentUser = username
  if (username) localStorage.setItem(SESSION_KEY, username)
  else localStorage.removeItem(SESSION_KEY)
}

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
    headers: { 'Content-Type': 'application/json', 'X-User': currentUser, ...(init.headers ?? {}) },
  })
  if (!res.ok) {
    let detail = res.statusText
    try { detail = (await res.json()).detail ?? detail } catch { /* not json */ }
    throw new ApiError(res.status, detail)
  }
  return (res.status === 204 ? undefined : await res.json()) as T
}

export const api = {
  users: () => req<DevUser[]>('/users'),
  me: () => req<Me>('/me'),
  kpis: () => req<KpiCard[]>('/me/kpis'),
  kpiDefinitions: () => req<KpiDef[]>('/me/kpi-definitions'),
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
  messages: (id: string, before?: number | null, limit = 20) =>
    req<{ items: Message[]; has_more: boolean; next_before: number | null }>(
      `/conversations/${id}/messages?limit=${limit}${before != null ? `&before=${before}` : ''}`),
  feedback: (messageId: string, rating: 1 | -1) =>
    req<void>(`/messages/${messageId}/feedback`, { method: 'POST', body: JSON.stringify({ rating }) }),
  toolCalls: (messageId: string) => req<ToolCallAudit[]>(`/messages/${messageId}/tool-calls`),
}

const filterQuery = (f: Partial<AdminFilters>, extra: Record<string, string | number | null | undefined> = {}) => {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries({ ...f, ...extra })) if (v !== '' && v != null) q.set(k, String(v))
  const s = q.toString()
  return s ? `?${s}` : ''
}

/** Governance screen (platform_admin role). */
export const adminApi = {
  admins: () => req<AdminUser[]>('/admins'),
  overview: (f: Partial<AdminFilters>) => req<UsageOverview>(`/admin/overview${filterQuery(f)}`),
  turns: (f: Partial<AdminFilters>, cursor?: string | null, limit = 50) =>
    req<{ items: TurnRow[]; next_cursor: string | null }>(`/admin/turns${filterQuery(f, { cursor, limit })}`),
  turn: (messageId: string) => req<TurnDetail>(`/admin/turns/${messageId}`),
}

/** Speech -> text: upload a recording, get the transcript. */
export async function transcribe(audio: Blob): Promise<string> {
  const form = new FormData()
  form.append('audio', audio, 'speech.wav')
  const res = await fetch('/api/voice/transcribe', { method: 'POST', headers: { 'X-User': currentUser }, body: form })
  if (!res.ok) throw new ApiError(res.status, (await res.json().catch(() => ({}))).detail ?? 'Transcription failed')
  return (await res.json()).text as string
}

/** Text -> speech for one part of an assistant message. */
export async function speakPart(messageId: string, part: number): Promise<{ audio: Blob; parts: number }> {
  const res = await fetch('/api/voice/speak', {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-User': currentUser },
    body: JSON.stringify({ message_id: messageId, part }),
  })
  if (!res.ok) throw new ApiError(res.status, 'Speech failed')
  return { audio: await res.blob(), parts: Number(res.headers.get('X-Voice-Parts') ?? '1') }
}

/** Text -> speech for one on-screen sentence of an assistant message (server verifies it belongs to it). */
export async function speakText(messageId: string, text: string): Promise<Blob> {
  const res = await fetch('/api/voice/speak', {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-User': currentUser },
    body: JSON.stringify({ message_id: messageId, text }),
  })
  if (!res.ok) throw new ApiError(res.status, 'Speech failed')
  return res.blob()
}

export type TurnEvent =
  | 'turn.started' | 'agent.step' | 'chart' | 'answer.delta' | 'answer.reset' | 'answer.completed'
  | 'conversation.title' | 'error' | 'done'

/** POST a message and consume the Server-Sent Events stream of the turn. */
export async function streamTurn(
  conversationId: string,
  content: string,
  onEvent: (event: TurnEvent, data: any) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`/api/conversations/${conversationId}/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-User': currentUser, Accept: 'text/event-stream' },
    body: JSON.stringify({ content }),
    signal,
  })
  if (!res.ok || !res.body) {
    let detail = res.statusText
    try { detail = (await res.json()).detail ?? detail } catch { /* not json */ }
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
