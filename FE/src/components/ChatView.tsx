/*
 * One conversation: sends questions, consumes the SSE events of a turn (agent steps, answer text, charts,
 * diagnoses, files, suggestions), renders the messages, follows the streaming answer, and handles attachments,
 * stop, voice mode, questions queued while an answer is written (sent one by one when it is done) and steering
 * the running answer with a queued question.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { alertsApi, api, ApiError, rememberModelLabels, streamTurn, uploadFile } from '../api'
import { alertsChanged } from '../alerts'
import { makeCompleter, type Vocabulary } from '../complete'
import { MAX_FILES_PER_CHAT, MAX_UPLOAD_MB, kindOf, pendingState, type PendingFile } from '../files'
import type { AlertBlock, Block, ChartBlock, CitationBlock, Conversation, Credits, FileBlock, Me, Message, Step, Upload } from '../types'
import { ChatFiles } from './ChatFiles'
import { Composer, type QueuedQuestion } from './Composer'
import { refillTime } from './Credits'
import { AssistantMessage, UserMessage } from './MessageItem'
import { VoiceFloater } from './VoiceFloater'
import { SpeechFeed, type LiveVoiceCall } from '../liveVoice'
import { useSettings } from '../settings'
import { Welcome } from './Welcome'
import { uc } from '../usecase'
import { DocViewer, type DocTarget } from './DocViewer'
import { DocViewerContext } from '../docViewer'

interface LiveTurn {
  user: Message
  assistantId: string | null
  steps: Step[]
  charts: ChartBlock[]
  sources: CitationBlock[]                 // rows of the live charts (sent with each chart event)
  files: FileBlock[]                       // files the Report Builder created this turn
  alerts: AlertBlock[]                     // alerts set or changed this turn
  draft: string
  running: boolean
  stopping: boolean                        // Stop pressed; waiting for the server to save what was done
  error: string | null
  context: { source: string; messages: number } | null
  steered: string[]                        // notes the copilot took from the user while writing this answer
}

const PAGE = 20
const STEER_RETRIES = 4                    // a steer sent right after the question can beat the turn's start
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
// The answer is done: a note still waiting to steer it arrived too late, so it is asked next instead
const lateNotes = (q: QueuedQuestion[]) => q.map((x) => (x.state === 'steering' ? { ...x, state: 'queued' as const } : x))
/** streamTurn, tried again on 409 up to `retries` times: a queued question goes out the moment the answer completes,
 *  which can beat the server freeing the chat. */
async function streamRetrying(retries: number, ...args: Parameters<typeof streamTurn>): Promise<void> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await streamTurn(...args)
    } catch (e) {
      if (attempt < retries && e instanceof ApiError && e.status === 409) { await sleep(700); continue }
      throw e
    }
  }
}
const textOf = (m: Message) => m.content.filter((b) => b.type === 'text').map((b) => (b as { text: string }).text).join('\n\n')

export function ChatView({ me, conversationId, focusKey, title, onCreated, onTitle, onActivity, pick, prefill, onFilesChanged, onChatFiles, onCredits, ask }: {
  me: Me
  conversationId: string | null
  focusKey?: number                                  // New chat (button or shortcut): put the cursor in the box
  title: string | null
  onCreated: (c: Conversation) => void
  onTitle: (id: string, title: string) => void
  onActivity: (id: string) => void
  pick?: { upload: Upload; n: number } | null        // "Use in this chat" from the files library
  prefill?: { text: string; n: number } | null       // an example question from the role guide -> composer
  onFilesChanged?: () => void
  onChatFiles?: (conversationId: string, count: number) => void   // keeps the sidebar paperclip in sync
  onCredits?: (credits: Credits) => void                           // balance after each turn
  // "Why did this alert fire?": ask this question in a new chat and link the chat to the notification
  ask?: { question: string; eventId: string; n: number } | null
}) {
  const [messages, setMessages] = useState<Message[]>([])
  const [hasMore, setHasMore] = useState(false)
  const [before, setBefore] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [loadingOlder, setLoadingOlder] = useState(false)
  const [live, setLive] = useState<LiveTurn | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [pending, setPending] = useState<PendingFile[]>([])          // composer attachments (not sent yet)
  const [chatFiles, setChatFiles] = useState<Upload[]>([])           // files attached to this chat
  const [dragging, setDragging] = useState(false)
  const [vocab, setVocab] = useState<Vocabulary | null>(null)        // inline completion vocabulary
  const completer = useMemo(() => makeCompleter(vocab), [vocab])
  const [fill, setFill] = useState<{ text: string; n: number } | null>(null)   // suggested question -> composer
  const [seenPrefill, setSeenPrefill] = useState(prefill)        // a new guide question: put it in the composer
  if (prefill !== seenPrefill) {
    setSeenPrefill(prefill)
    if (prefill) setFill((f) => ({ text: prefill.text, n: (f?.n ?? 0) + 1 }))
  }
  const [suggesting, setSuggesting] = useState(false)                // "ask next" being generated
  const [queue, setQueue] = useState<QueuedQuestion[]>([])           // typed while an answer was being written
  const [docView, setDocView] = useState<DocTarget | null>(null)     // a document open in the side viewer
  const openDoc = useCallback((docId: string, section?: string | null) =>
    setDocView({ docId, section: section ?? null, n: Date.now() }), [])

  useEffect(() => { api.autocomplete().then(setVocab).catch(() => {}) }, [])

  // Display names of the chat models, for the model shown under each answer (the model is picked in Settings)
  useEffect(() => { api.chatModels().then(({ models }) => rememberModelLabels(models)).catch(() => {}) }, [])

  const scroller = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  // Follow the answer while it streams, like a terminal: stay pinned to the bottom until the user scrolls up, then
  // leave the view alone and offer a jump-to-bottom button (with a ring while the answer is still being written).
  const stickToBottom = useRef(true)
  const [atBottom, setAtBottom] = useState(true)
  const keepOffset = useRef<number | null>(null)
  const justCreated = useRef<string | null>(null)
  const runningCid = useRef<string | null>(null)     // the conversation whose turn is streaming (for Stop)
  // Voice mode: what the user says is sent like typed text; every answer is read aloud while the call is on
  const [voiceOpen, setVoiceOpen] = useState(false)
  const prefs = useSettings()
  const [justDone, setJustDone] = useState<string | null>(null)   // auto read-aloud: the answer that just completed
  const voiceCall = useRef<LiveVoiceCall | null>(null)
  const heard = useRef<string | null>(null)           // the latest thing said, waiting for the current turn to end
  const [heardTick, setHeardTick] = useState(0)

  // Load the newest page when switching conversations (skip for a chat we just created)
  useEffect(() => {
    setNotice(null)
    if (!conversationId) { setMessages([]); setHasMore(false); setLive(null); setQueue([]); setDocView(null); return }
    if (justCreated.current === conversationId) { justCreated.current = null; return }
    setQueue([])                           // a queue belongs to the chat it was typed in
    setDocView(null)
    let alive = true
    setLoading(true)
    setLive(null)
    api.messages(conversationId, null, PAGE).then((p) => {
      if (!alive) return
      stickToBottom.current = true
      setMessages(p.items); setHasMore(p.has_more); setBefore(p.next_before)
    }).catch((e) => alive && setNotice(String(e.message ?? e))).finally(() => alive && setLoading(false))
    return () => { alive = false }
  }, [conversationId])

  // Files attached to this chat (session documents)
  useEffect(() => {
    setChatFiles([])
    if (justCreated.current !== conversationId) setPending([])      // switching chats drops unsent attachments
    if (!conversationId) return
    let alive = true
    api.conversationUploads(conversationId).then((f) => {
      if (!alive) return
      setChatFiles(f)
      onChatFiles?.(conversationId, f.length)
    }).catch(() => {})
    return () => { alive = false }
  }, [conversationId])

  // Poll files that are still being processed (composer chips and the chat's file list)
  const processing = [...pending.map((p) => p.upload), ...chatFiles].filter((u) => u?.status === 'processing')
    .map((u) => u!.upload_id)
  const processingKey = [...new Set(processing)].sort().join(',')
  useEffect(() => {
    if (!processingKey) return
    const t = setInterval(async () => {
      const fresh = await Promise.all(processingKey.split(',').map((id) => api.upload(id).catch(() => null)))
      const byId = new Map(fresh.filter(Boolean).map((u) => [u!.upload_id, u!]))
      if (![...byId.values()].some((u) => u.status !== 'processing')) return
      setPending((l) => l.map((p) => (p.upload && byId.has(p.upload.upload_id) ? { ...p, upload: byId.get(p.upload.upload_id)! } : p)))
      setChatFiles((l) => l.map((u) => byId.get(u.upload_id) ?? u))
      onFilesChanged?.()
    }, 1500)
    return () => clearInterval(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [processingKey])

  const addFiles = (files: File[]) => {
    const inChat = new Set(chatFiles.map((f) => f.filename))
    const room = MAX_FILES_PER_CHAT - chatFiles.length - pending.length
    const problems: string[] = []
    const ok = files.filter((f) => {
      if (!kindOf(f.name)) { problems.push(`${f.name}: unsupported type`); return false }
      if (f.size > MAX_UPLOAD_MB * 1024 * 1024) { problems.push(`${f.name}: larger than ${MAX_UPLOAD_MB} MB`); return false }
      if (inChat.has(f.name)) { problems.push(`${f.name} is already in this chat`); return false }
      return true
    })
    if (ok.length > room) problems.push(`A chat can use at most ${MAX_FILES_PER_CHAT} files`)
    setNotice(problems.length ? problems.join(' · ') : null)
    for (const file of ok.slice(0, Math.max(0, room))) {
      const key = `${file.name}-${file.size}-${Math.random().toString(36).slice(2, 8)}`
      const { done, abort } = uploadFile(file, (fr) => setPending((l) => l.map((p) => (p.key === key ? { ...p, progress: fr } : p))))
      setPending((l) => [...l, { key, name: file.name, size: file.size, progress: 0, upload: null, error: null, abort }])
      done.then((u) => { setPending((l) => l.map((p) => (p.key === key ? { ...p, upload: u, progress: 1 } : p))); onFilesChanged?.() })
        .catch((e: Error) => setPending((l) => l.map((p) => (p.key === key ? { ...p, error: e.message } : p))))
    }
  }

  const removePending = (key: string) => {
    const p = pending.find((x) => x.key === key)
    setPending((l) => l.filter((x) => x.key !== key))
    if (!p) return
    if (!p.upload) p.abort?.()
    else if (!p.fromLibrary) api.deleteUpload(p.upload.upload_id).then(() => onFilesChanged?.()).catch(() => {})  // never sent
  }

  // "Use in this chat" from the library
  useEffect(() => {
    if (!pick) return
    const u = pick.upload
    if (chatFiles.some((f) => f.upload_id === u.upload_id) || pending.some((p) => p.upload?.upload_id === u.upload_id)) {
      setNotice(`${u.filename} is already in this chat`)
      return
    }
    setPending((l) => [...l, { key: `lib-${u.upload_id}`, name: u.filename, size: u.size_bytes, progress: 1, upload: u,
                               error: null, fromLibrary: true }])
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pick?.n])

  // Lazy-load older messages when scrolled near the top; keep the viewport anchored
  const loadOlder = useCallback(async () => {
    if (!conversationId || !hasMore || loadingOlder) return
    setLoadingOlder(true)
    const el = scroller.current
    keepOffset.current = el ? el.scrollHeight - el.scrollTop : null
    try {
      const p = await api.messages(conversationId, before, PAGE)
      setMessages((m) => [...p.items, ...m]); setHasMore(p.has_more); setBefore(p.next_before)
    } finally { setLoadingOlder(false) }
  }, [conversationId, hasMore, loadingOlder, before])

  useLayoutEffect(() => {
    const el = scroller.current
    if (!el) return
    if (keepOffset.current != null) {
      el.scrollTop = el.scrollHeight - keepOffset.current
      keepOffset.current = null
    } else if (stickToBottom.current) {
      el.scrollTop = el.scrollHeight
    }
  }, [messages, live])

  // Content also grows after a state change (charts and the driver-tree diagram render later): keep following it
  useEffect(() => {
    const el = scroller.current, box = inner.current
    if (!el || !box || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => {
      if (stickToBottom.current && keepOffset.current == null) el.scrollTop = el.scrollHeight
    })
    ro.observe(box)
    return () => ro.disconnect()
  }, [])

  const onScroll = () => {
    const el = scroller.current
    if (!el) return
    stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80
    setAtBottom(stickToBottom.current)
    if (el.scrollTop < 80) loadOlder()
  }

  const jumpToBottom = () => {
    const el = scroller.current
    if (!el) return
    stickToBottom.current = true
    setAtBottom(true)
    el.scrollTop = el.scrollHeight
  }

  // Refresh a cached answer: ask the same question again from the same point, bypassing the answer cache. The
  // new exchange replaces the cached one on screen (on the server it is a sibling branch, like a regenerate).
  const refresh = (index: number) => {
    const question = messages[index - 1]
    if (live?.running || !question || question.role !== 'user') return
    const text = question.content.filter((b) => b.type === 'text').map((b) => (b as { text: string }).text).join('\n')
    send(text, { parentMessageId: question.parent_message_id, cache: 'refresh', replaceFrom: index - 1 })
  }

  // retries: how often to try again when the chat is still busy (queued questions; see streamRetrying)
  const send = async (text: string, opts: { parentMessageId?: string | null; cache?: 'use' | 'refresh'; replaceFrom?: number; retries?: number
                                            alertEventId?: string } = {}) => {
    if (live?.running) return
    setNotice(null)
    stickToBottom.current = true
    const replaced = opts.replaceFrom != null ? messages.slice(opts.replaceFrom) : []
    if (opts.replaceFrom != null) setMessages((m) => m.slice(0, opts.replaceFrom))
    const sending = opts.replaceFrom != null ? [] : pending.filter((p) => p.upload && pendingState(p) !== 'failed')
    const attachmentIds = sending.map((p) => p.upload!.upload_id)
    const attachBlocks: Block[] = sending.map((p) => ({ type: 'attachment', upload_id: p.upload!.upload_id,
      filename: p.upload!.filename, doc_kind: p.upload!.doc_kind, size_bytes: p.upload!.size_bytes }))
    const keep = pending
    completer.learn(text)
    if (opts.replaceFrom == null) setPending((l) => l.filter((p) => pendingState(p) === 'failed'))
    const temp: Message = { message_id: `temp-${Date.now()}`, parent_message_id: null, role: 'user',
      content: [{ type: 'text', text }, ...attachBlocks], status: 'complete', created_at: new Date().toISOString() }
    setLive({ user: temp, assistantId: null, steps: [], charts: [], sources: [], files: [], alerts: [], draft: '',
              running: true, stopping: false, error: null, context: null, steered: [] })

    let cid = conversationId
    let userMsg = temp                     // replaced by the persisted message on turn.started
    const voice = new SpeechFeed(() => voiceCall.current)    // reads the answer aloud when voice mode is on
    let draft = ''
    try {
      if (!cid) {
        const c = await api.createConversation()
        cid = c.conversation_id
        justCreated.current = cid
        onCreated(c)
        if (opts.alertEventId) alertsApi.linkConversation(opts.alertEventId, cid).then(alertsChanged).catch(() => {})
      }
      const id = cid
      runningCid.current = id
      await streamRetrying(opts.retries ?? 0, id, text, (event, data) => {
        switch (event) {
          case 'turn.started':
            userMsg = data.user_message
            setLive((l) => l && { ...l, user: data.user_message, assistantId: data.assistant_message_id,
                                  context: data.context })
            onActivity(id)
            break
          case 'steer.applied': {      // the copilot took these notes: they leave the queue and show with the answer
            const texts = (data.texts ?? []) as string[]
            setLive((l) => l && { ...l, steered: [...l.steered, ...texts] })
            setQueue((q) => {
              let rest = q
              for (const t of texts) {
                const i = rest.findIndex((x) => x.state === 'steering' && x.text === t)
                const j = i >= 0 ? i : rest.findIndex((x) => x.state === 'steering')
                if (j >= 0) rest = rest.filter((_, k) => k !== j)
              }
              return rest
            })
            break
          }
          case 'agent.step':
            setLive((l) => {
              if (!l) return l
              const i = l.steps.findIndex((s) => s.id === data.id)
              const steps = i < 0 ? [...l.steps, data] : l.steps.map((s, j) => (j === i ? { ...s, ...data } : s))
              return { ...l, steps }
            })
            break
          case 'chart':
            setLive((l) => l && { ...l, charts: [...l.charts, data.chart],
                                  sources: [...l.sources, ...((data.sources ?? []) as CitationBlock[])
                                    .filter((c) => !l.sources.some((x) => x.id === c.id))] })
            break
          case 'diagnosis': {       // a driver-tree walk: drawn as soon as the Diagnostic Analyst returns it
            const src = data.source as CitationBlock
            setLive((l) => l && { ...l, sources: [...l.sources.filter((x) => x.id !== src.id), src] })
            break
          }
          case 'alert': {           // an alert set or changed by this turn: its card shows under the answer
            const a = data.alert as AlertBlock
            setLive((l) => l && { ...l, alerts: [...l.alerts.filter((x) => x.rule_id !== a.rule_id), a] })
            alertsChanged()
            break
          }
          case 'file':
            setLive((l) => l && { ...l, files: [...l.files, { type: 'file', ...data.file } as FileBlock] })
            onFilesChanged?.()
            break
          case 'answer.delta':
            draft += data.text
            voice.push(draft)
            setLive((l) => l && { ...l, draft: l.draft + data.text })
            break
          case 'answer.reset':
            draft = ''
            voice.reset()
            setLive((l) => l && { ...l, draft: '' })
            break
          case 'answer.completed':
            setQueue(lateNotes)
            voice.finish(draft || textOf(data.message as Message))
            setMessages((m) => [...m, userMsg, data.message])
            setJustDone((data.message as Message).message_id)
            setLive(null)
            setSuggesting(true)
            if (attachmentIds.length) {
              api.conversationUploads(id).then((f) => { setChatFiles(f); onChatFiles?.(id, f.length) }).catch(() => {})
              onFilesChanged?.()
            }
            break
          case 'turn.cancelled':          // stopped: the partial answer was saved; it replaces the live view
            setQueue(lateNotes)
            setMessages((m) => [...m, userMsg, data.message])
            setLive(null)
            break
          case 'suggestions':
            setSuggesting(false)
            ;(data.questions as string[]).forEach((q) => completer.learn(q))
            setMessages((ms) => ms.map((m) => (m.message_id === data.message_id
              ? { ...m, metadata: { ...m.metadata, suggestions: data.questions } } : m)))
            break
          case 'done':
            setSuggesting(false)
            break
          case 'conversation.title':
            onTitle(data.conversation_id, data.title)
            break
          case 'credits':
            onCredits?.(data as Credits)
            break
          case 'error':
            voice.say(data.message)
            setQueue(lateNotes)
            setLive((l) => l && { ...l, running: false, error: data.message })
            break
        }
      }, undefined, attachmentIds, { parentMessageId: opts.parentMessageId, cache: opts.cache })
    } catch (e) {
      setSuggesting(false)
      if (replaced.length) { setMessages((m) => [...m, ...replaced]); setLive(null) }   // put the cached answer back
      const msg = e instanceof ApiError && e.status === 409 ? 'A reply is still being generated. Try again in a moment.'
        : e instanceof ApiError && e.status === 402 ? e.message
        : `Couldn't send: ${(e as Error).message}`
      if (e instanceof ApiError && e.status === 402) api.credits().then((c) => onCredits?.(c)).catch(() => {})
      voice.say(msg)
      setLive((l) => l && { ...l, running: false, error: msg })
      if (e instanceof ApiError && attachmentIds.length) setPending(keep)     // rejected: keep the files for a retry
    } finally {
      runningCid.current = null
    }
  }

  // "Why did this alert fire?" (Alerts panel): the question is asked in a new chat, linked to the notification
  const asked = useRef(0)
  useEffect(() => {
    if (!ask || asked.current === ask.n || conversationId || live?.running) return
    asked.current = ask.n
    send(ask.question, { alertEventId: ask.eventId })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ask?.n, conversationId])

  // Stop: the server cancels the agents and saves what was done; the stream then ends with `turn.cancelled`.
  const stop = async () => {
    const id = runningCid.current
    if (!live?.running || live.stopping || !id) return
    setLive((l) => l && { ...l, stopping: true })
    for (let attempt = 0; attempt < 4; attempt++) {
      try {
        await api.stopTurn(id)
        return
      } catch (e) {
        // 409 right after sending: the turn hasn't started on the server yet, so try again shortly
        if (e instanceof ApiError && e.status === 409 && attempt < 3) { await new Promise((r) => setTimeout(r, 400)); continue }
        setLive((l) => l && { ...l, stopping: false })
        if (!(e instanceof ApiError && e.status === 409)) setNotice(`Couldn't stop the answer: ${(e as Error).message}`)
        return
      }
    }
  }

  // Queued questions: sent one at a time once the answer being written is done (or stopped)
  const enqueue = (text: string) =>
    setQueue((q) => [...q, { id: `q-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, text, state: 'queued' }])
  const unqueue = (qid: string) => setQueue((q) => q.filter((x) => x.id !== qid))
  useEffect(() => {
    const next = queue[0]
    if (live?.running || !next || next.state !== 'queued' || me.credits.exhausted || heard.current) return
    const t = setTimeout(() => {
      setQueue((q) => q.filter((x) => x.id !== next.id))
      send(next.text, { retries: 3 })
    }, 400)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live?.running, queue])

  // Steer: a queued question changes the answer being written instead of waiting its turn
  const steer = async (qid: string) => {
    const item = queue.find((x) => x.id === qid)
    if (!item || !live?.running || live.stopping) return
    setQueue((q) => q.map((x) => (x.id === qid ? { ...x, state: 'steering' } : x)))
    for (let attempt = 0; attempt < STEER_RETRIES; attempt++) {
      const id = runningCid.current
      try {
        if (!id) throw new ApiError(409, 'not started')     // the chat is still being created
        await api.steerTurn(id, item.text)
        return                                              // `steer.applied` takes it out of the queue
      } catch (e) {
        if (e instanceof ApiError && e.status === 409 && attempt < STEER_RETRIES - 1) { await sleep(400); continue }
        setQueue((q) => q.map((x) => (x.id === qid ? { ...x, state: 'queued' } : x)))   // asked next instead
        if (!(e instanceof ApiError && e.status === 409)) setNotice(`Couldn't steer the answer: ${(e as Error).message}`)
        return
      }
    }
  }

  const empty = !conversationId && !live
  const isFileDrag = (e: React.DragEvent) => e.dataTransfer.types.includes('Files')
  // Voice mode: something said while an answer is still coming stops that answer (like pressing Stop) and is
  // sent once the stopped turn is saved; otherwise it is sent at once
  const onUtterance = (text: string) => {
    heard.current = text
    setHeardTick((n) => n + 1)
    if (live?.running && !live.error) stop()
  }
  useEffect(() => {
    if (!heard.current || live?.running) return
    const text = heard.current
    heard.current = null
    send(text)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [heardTick, live?.running])
  const endVoice = () => setVoiceOpen(false)
  const voiceDetail = live?.steps.filter((s) => s.status === 'running' && s.label).at(-1)?.label

  return (
    <DocViewerContext.Provider value={openDoc}>
    <main className={`chat ${dragging ? 'is-dragging' : ''} ${docView ? 'has-side' : ''}`}
          onDragOver={(e) => { if (isFileDrag(e)) { e.preventDefault(); setDragging(true) } }}
          onDragLeave={(e) => { if (e.currentTarget === e.target || !e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false) }}
          onDrop={(e) => { if (!isFileDrag(e)) return; e.preventDefault(); setDragging(false); addFiles([...e.dataTransfer.files]) }}>
      {dragging && <div className="drop-overlay"><div>Drop files to attach<span className="muted small">PDF, PowerPoint, Word, Excel, CSV, Markdown, text · up to {MAX_UPLOAD_MB} MB</span></div></div>}
      <header className="chat-head">
        <div className="chat-title">{conversationId ? (title ?? 'New chat') : 'New chat'}</div>
        <div className="scope">
          {chatFiles.length > 0 && <ChatFiles files={chatFiles} />}
          <span className="persona">{me.personas[0]?.display_name}</span>
          <span className="muted">{me.scope.map((s) => s.id).join(' · ')}</span>
          {live?.context && (
            <span className="ctx" title="Conversation context passed to the model">
              context: {live.context.messages} msg · {live.context.source.replace('rehydrated:', 'rehydrated (')}{live.context.source.startsWith('rehydrated') ? ')' : ''}
            </span>
          )}
        </div>
      </header>

      <div className="messages" ref={scroller} onScroll={onScroll}>
        <div className="messages-inner" ref={inner}>
          {empty && <Welcome me={me} onPick={send} />}
          {loading && <div className="muted center">Loading conversation…</div>}
          {loadingOlder && <div className="muted center small">Loading earlier messages…</div>}
          {!hasMore && messages.length > 0 && <div className="muted center small">Start of conversation</div>}
          {messages.map((m, i) => m.role === 'user'
            ? <UserMessage key={m.message_id} message={m} me={me} />
            : <AssistantMessage key={m.message_id} message={m}
                                followUps={!live && i === messages.length - 1 && m.status === 'complete'
                                  ? (m.metadata?.suggestions as string[] | undefined) ?? [] : undefined}
                                suggesting={!live && i === messages.length - 1 && suggesting}
                                onFollowUp={(q) => setFill((f) => ({ text: q, n: (f?.n ?? 0) + 1 }))}
                                onRefresh={!live && i === messages.length - 1 && m.metadata?.cache ? () => refresh(i) : undefined}
                                autoRead={prefs.auto_read_aloud && !voiceOpen && m.message_id === justDone} />)}
          {live && (
            <>
              <UserMessage message={live.user} me={me} />
              {live.error
                ? <div className="msg msg-assistant is-error"><div className="avatar">!</div>
                    <div className="assistant-body error-text">{live.error}</div></div>
                : <AssistantMessage
                    message={{ message_id: live.assistantId ?? 'pending', parent_message_id: null, role: 'assistant',
                               content: [], status: 'streaming', created_at: '' }}
                    live={{ steps: live.steps, running: live.running, draft: live.draft, charts: live.charts,
                            sources: live.sources, files: live.files, alerts: live.alerts, steered: live.steered }} />}
              {live.running && !live.error && live.stopping &&
                <div className="stopping-note muted small" role="status"><span className="spinner" /> Stopping… saving what was done so far</div>}
            </>
          )}
          {notice && <div className="error-text center">{notice}</div>}
          {!atBottom && (() => {
            const writing = !!live?.running && !live.error
            return (
              <div className="jump-wrap">
                <button type="button" className={`jump-bottom${writing ? ' is-writing' : ''}`} onClick={jumpToBottom}
                        aria-label={writing ? 'Still writing: jump to the latest' : 'Jump to the latest'}
                        title={writing ? 'Still writing… jump to the latest' : 'Jump to the latest'}>
                  <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
                    <path d="M8 3v9M3.5 7.5 8 12l4.5-4.5" fill="none" stroke="currentColor" strokeWidth="1.6"
                          strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </button>
              </div>
            )
          })()}
        </div>
      </div>

      <div className="composer-wrap">
        <Composer onSend={send} disabled={!!live?.running} attachments={pending}
                  focusKey={`${conversationId ?? 'new'}:${focusKey ?? 0}`}
                  onQueue={enqueue} queued={queue} onUnqueue={unqueue}
                  onSteer={live?.running && !live.error && !live.stopping ? steer : undefined}
                  onLiveVoice={() => setVoiceOpen((o) => !o)} liveOn={voiceOpen}
                  liveFloater={<VoiceFloater callRef={voiceCall} conversationId={conversationId} busy={!!live?.running && !live.error}
                                             detail={voiceDetail} onUtterance={onUtterance} onEnded={endVoice} />}
                  onStop={live?.running && !live.error ? stop : undefined} stopping={!!live?.stopping}
                  locked={me.credits.exhausted ? `You've used today's credits. They refill at ${refillTime(me.credits)}.` : null} onAttach={addFiles} onRemoveAttachment={removePending}
                  completer={completer} fill={fill}
                  placeholder={live?.running ? 'Working on your answer… (Esc to stop)'
                    : pending.length ? 'Ask about the attached files…' : (uc.composer_placeholder ?? `Ask about your data, the ${uc.words.knowledge}, or attach files…`)} />
        <div className="disclaimer muted small">{uc.disclaimer ?? `Answers are generated from your data, the ${uc.words.knowledge} and the files you attach. Check the sources.`}</div>
      </div>
    </main>
    {docView && <DocViewer target={docView} onClose={() => setDocView(null)} />}
    </DocViewerContext.Provider>
  )
}
