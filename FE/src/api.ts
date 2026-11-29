import type {
  AdminFilters, AdminUser, Conversation, DevUser, KpiCard, KpiDef, Me, Message, ToolCallAudit, TurnDetail, TurnRow,
  Upload, UsageOverview,
} from './types'
import type { Vocabulary } from './complete'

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
  /** Sign-in: the API builds this user's session context (prompt variables) in Redis and returns /me. */
  startSession: () => req<Me>('/session', { method: 'POST', body: '{}' }),
  endSession: () => req<void>('/session', { method: 'DELETE' }),
  kpis: () => req<KpiCard[]>('/me/kpis'),
  kpiDefinitions: () => req<KpiDef[]>('/me/kpi-definitions'),
  autocomplete: () => req<Vocabulary>('/me/autocomplete'),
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
  // user uploads (library + files attached to a chat)
  uploads: () => req<Upload[]>('/uploads'),
  upload: (id: string) => req<Upload>(`/uploads/${id}`),
  deleteUpload: (id: string) => req<void>(`/uploads/${id}`, { method: 'DELETE' }),
  conversationUploads: (cid: string) => req<Upload[]>(`/conversations/${cid}/uploads`),
}

/** Upload one file (multipart) with progress. The server stores it and processes it in the background. */
export function uploadFile(file: File, onProgress?: (fraction: number) => void): { done: Promise<Upload>; abort: () => void } {
  const xhr = new XMLHttpRequest()
  const done = new Promise<Upload>((resolve, reject) => {
    xhr.open('POST', '/api/uploads')
    xhr.setRequestHeader('X-User', currentUser)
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

/** Download the original file (the API needs the X-User header, so fetch it and hand the blob to the browser). */
export async function downloadUpload(u: Pick<Upload, 'upload_id' | 'filename'>): Promise<void> {
  const res = await fetch(`/api/uploads/${u.upload_id}/content`, { headers: { 'X-User': currentUser } })
  if (!res.ok) throw new ApiError(res.status, 'Download failed')
  const url = URL.createObjectURL(await res.blob())
  const a = Object.assign(document.createElement('a'), { href: url, download: u.filename })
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
  | 'suggestions' | 'conversation.title' | 'error' | 'done'

/** POST a message and consume the Server-Sent Events stream of the turn. */
export async function streamTurn(
  conversationId: string,
  content: string,
  onEvent: (event: TurnEvent, data: any) => void,
  signal?: AbortSignal,
  attachmentIds: string[] = [],
): Promise<void> {
  const res = await fetch(`/api/conversations/${conversationId}/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-User': currentUser, Accept: 'text/event-stream' },
    body: JSON.stringify({ content, attachment_ids: attachmentIds }),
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
