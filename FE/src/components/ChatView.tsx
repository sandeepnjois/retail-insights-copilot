import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api, ApiError, streamTurn } from '../api'
import type { ChartBlock, Conversation, Me, Message, Step } from '../types'
import { Composer } from './Composer'
import { AssistantMessage, UserMessage } from './MessageItem'
import { Welcome } from './Welcome'

interface LiveTurn {
  user: Message
  assistantId: string | null
  steps: Step[]
  charts: ChartBlock[]
  draft: string
  running: boolean
  error: string | null
  context: { source: string; messages: number } | null
}

const PAGE = 20

export function ChatView({ me, conversationId, title, onCreated, onTitle, onActivity }: {
  me: Me
  conversationId: string | null
  title: string | null
  onCreated: (c: Conversation) => void
  onTitle: (id: string, title: string) => void
  onActivity: (id: string) => void
}) {
  const [messages, setMessages] = useState<Message[]>([])
  const [hasMore, setHasMore] = useState(false)
  const [before, setBefore] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [loadingOlder, setLoadingOlder] = useState(false)
  const [live, setLive] = useState<LiveTurn | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const scroller = useRef<HTMLDivElement>(null)
  const stickToBottom = useRef(true)
  const keepOffset = useRef<number | null>(null)
  const justCreated = useRef<string | null>(null)

  // Load the newest page when switching conversations (skip for a chat we just created)
  useEffect(() => {
    setNotice(null)
    if (!conversationId) { setMessages([]); setHasMore(false); setLive(null); return }
    if (justCreated.current === conversationId) { justCreated.current = null; return }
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

  const onScroll = () => {
    const el = scroller.current
    if (!el) return
    stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80
    if (el.scrollTop < 80) loadOlder()
  }

  const send = async (text: string) => {
    if (live?.running) return
    setNotice(null)
    stickToBottom.current = true
    const temp: Message = { message_id: `temp-${Date.now()}`, parent_message_id: null, role: 'user',
      content: [{ type: 'text', text }], status: 'complete', created_at: new Date().toISOString() }
    setLive({ user: temp, assistantId: null, steps: [], charts: [], draft: '', running: true, error: null, context: null })

    let cid = conversationId
    let userMsg = temp                     // replaced by the persisted message on turn.started
    try {
      if (!cid) {
        const c = await api.createConversation()
        cid = c.conversation_id
        justCreated.current = cid
        onCreated(c)
      }
      const id = cid
      await streamTurn(id, text, (event, data) => {
        switch (event) {
          case 'turn.started':
            userMsg = data.user_message
            setLive((l) => l && { ...l, user: data.user_message, assistantId: data.assistant_message_id,
                                  context: data.context })
            onActivity(id)
            break
          case 'agent.step':
            setLive((l) => {
              if (!l) return l
              const i = l.steps.findIndex((s) => s.id === data.id)
              const steps = i < 0 ? [...l.steps, data] : l.steps.map((s, j) => (j === i ? { ...s, ...data } : s))
              return { ...l, steps }
            })
            break
          case 'chart':
            setLive((l) => l && { ...l, charts: [...l.charts, data.chart] })
            break
          case 'answer.delta':
            setLive((l) => l && { ...l, draft: l.draft + data.text })
            break
          case 'answer.reset':
            setLive((l) => l && { ...l, draft: '' })
            break
          case 'answer.completed':
            setMessages((m) => [...m, userMsg, data.message])
            setLive(null)
            break
          case 'conversation.title':
            onTitle(data.conversation_id, data.title)
            break
          case 'error':
            setLive((l) => l && { ...l, running: false, error: data.message })
            break
        }
      })
    } catch (e) {
      const msg = e instanceof ApiError && e.status === 409 ? 'A reply is still being generated. Try again in a moment.'
        : `Couldn't send: ${(e as Error).message}`
      setLive((l) => l && { ...l, running: false, error: msg })
    }
  }

  const empty = !conversationId && !live
  return (
    <main className="chat">
      <header className="chat-head">
        <div className="chat-title">{conversationId ? (title ?? 'New chat') : 'New chat'}</div>
        <div className="scope">
          <span className="persona">{me.personas[0]?.display_name}</span>
          <span className="muted">{me.stores.map((s) => s.store_id).join(' · ')}</span>
          {live?.context && (
            <span className="ctx" title="Conversation context passed to the model">
              context: {live.context.messages} msg · {live.context.source.replace('rehydrated:', 'rehydrated (')}{live.context.source.startsWith('rehydrated') ? ')' : ''}
            </span>
          )}
        </div>
      </header>

      <div className="messages" ref={scroller} onScroll={onScroll}>
        <div className="messages-inner">
          {empty && <Welcome me={me} onPick={send} />}
          {loading && <div className="muted center">Loading conversation…</div>}
          {loadingOlder && <div className="muted center small">Loading earlier messages…</div>}
          {!hasMore && messages.length > 0 && <div className="muted center small">Start of conversation</div>}
          {messages.map((m) => m.role === 'user'
            ? <UserMessage key={m.message_id} message={m} />
            : <AssistantMessage key={m.message_id} message={m} />)}
          {live && (
            <>
              <UserMessage message={live.user} />
              {live.error
                ? <div className="msg msg-assistant is-error"><div className="avatar">!</div>
                    <div className="assistant-body error-text">{live.error}</div></div>
                : <AssistantMessage
                    message={{ message_id: live.assistantId ?? 'pending', parent_message_id: null, role: 'assistant',
                               content: [], status: 'streaming', created_at: '' }}
                    live={{ steps: live.steps, running: live.running, draft: live.draft, charts: live.charts }} />}
            </>
          )}
          {notice && <div className="error-text center">{notice}</div>}
        </div>
      </div>

      <div className="composer-wrap">
        <Composer onSend={send} disabled={!!live?.running}
                  placeholder={live?.running ? 'Working on your answer…' : 'Ask about sales, stock, labor, or what the SOPs require…'} />
        <div className="disclaimer muted small">Answers are generated from your stores' data and SOPs. Check the sources.</div>
      </div>
    </main>
  )
}
