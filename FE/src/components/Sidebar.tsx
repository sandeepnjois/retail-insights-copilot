import { useEffect, useRef, useState } from 'react'
import type { Conversation, Me } from '../types'
import { BackIcon, PinIcon } from './Icons'

function group(c: Conversation): string {
  const t = new Date(c.last_message_at ?? c.created_at)
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const days = Math.floor((today.getTime() - new Date(t).setHours(0, 0, 0, 0)) / 86_400_000)
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  if (days < 7) return 'Previous 7 days'
  if (days < 30) return 'Previous 30 days'
  return t.toLocaleString(undefined, { month: 'long', year: 'numeric' })
}

const initials = (name: string) => name.split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase()

function ConvItem({ c, active, onSelect, onPin, onRename, onAskDelete }: {
  c: Conversation
  active: boolean
  onSelect: () => void
  onPin: () => void
  onRename: (title: string) => void
  onAskDelete: () => void
}) {
  const [menu, setMenu] = useState(false)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(c.title ?? '')
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {            // close the menu on outside click / Esc
    if (!menu) return
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !ref.current?.contains(e.target as Node)) setMenu(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', close)
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close) }
  }, [menu])

  const commit = () => {
    const t = draft.trim()
    setEditing(false)
    if (t && t !== c.title) onRename(t)
    else setDraft(c.title ?? '')
  }

  return (
    <div ref={ref} className={`conv ${active ? 'is-active' : ''} ${menu ? 'menu-open' : ''}`} onClick={() => !editing && onSelect()}>
      {editing ? (
        <input
          className="conv-rename"
          value={draft}
          autoFocus
          maxLength={200}
          onFocus={(e) => e.target.select()}
          onChange={(e) => setDraft(e.target.value)}
          onClick={(e) => e.stopPropagation()}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') commit()
            if (e.key === 'Escape') { setDraft(c.title ?? ''); setEditing(false) }
          }}
        />
      ) : (
        <span className="conv-title" title={c.title ?? 'New chat'}>{c.title ?? 'New chat'}</span>
      )}
      {c.is_pinned && !editing && <PinIcon className="pin-mark" />}
      {!editing && (
        <button type="button" className="conv-more" aria-label="Conversation options" aria-haspopup="menu"
                onClick={(e) => { e.stopPropagation(); setMenu(!menu) }}>⋮</button>
      )}
      {menu && (
        <div className="conv-menu" role="menu" onClick={(e) => e.stopPropagation()}>
          <button type="button" role="menuitem" onClick={() => { setMenu(false); onPin() }}>
            <span className="mi"><PinIcon /></span>{c.is_pinned ? 'Unpin' : 'Pin'}
          </button>
          <button type="button" role="menuitem" onClick={() => { setMenu(false); setDraft(c.title ?? ''); setEditing(true) }}>
            <span className="mi">✎</span>Rename
          </button>
          <button type="button" role="menuitem" className="danger" onClick={() => { setMenu(false); onAskDelete() }}>
            <span className="mi">🗑</span>Delete
          </button>
        </div>
      )}
    </div>
  )
}

function ConfirmDelete({ conv, onCancel, onConfirm }: { conv: Conversation; onCancel: () => void; onConfirm: () => void }) {
  const cancelRef = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    cancelRef.current?.focus()
    const key = (e: KeyboardEvent) => e.key === 'Escape' && onCancel()
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onCancel])
  return (
    <div className="modal-backdrop" onMouseDown={onCancel}>
      <div className="modal" role="alertdialog" aria-modal="true" aria-labelledby="del-title" onMouseDown={(e) => e.stopPropagation()}>
        <h3 id="del-title">Delete chat?</h3>
        <p>Are you sure you want to delete <strong>“{conv.title ?? 'New chat'}”</strong>? It will be removed from your
          history. This can't be undone.</p>
        <div className="modal-actions">
          <button type="button" ref={cancelRef} className="btn" onClick={onCancel}>Cancel</button>
          <button type="button" className="btn btn-danger" onClick={onConfirm}>Delete</button>
        </div>
      </div>
    </div>
  )
}

export function Sidebar(props: {
  me: Me
  pinned: Conversation[]
  recent: Conversation[]
  hasMore: boolean
  loading: boolean
  loadMore: () => void
  activeId: string | null
  onSelect: (id: string) => void
  onNew: () => void
  onPin: (c: Conversation) => void
  onRename: (c: Conversation, title: string) => void
  onDelete: (c: Conversation) => void
  onSwitchPersona: () => void
}) {
  const { recent, pinned, hasMore, loading, loadMore, me } = props
  const listRef = useRef<HTMLDivElement>(null)
  const sentinel = useRef<HTMLDivElement>(null)
  const [confirm, setConfirm] = useState<Conversation | null>(null)
  const isDm = me.access_level === 'DISTRICT'

  // Lazy-load older sessions when the bottom of the list scrolls into view
  useEffect(() => {
    const el = sentinel.current
    if (!el) return
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting && hasMore && !loading) loadMore() },
                                        { root: listRef.current, rootMargin: '120px' })
    io.observe(el)
    return () => io.disconnect()
  }, [hasMore, loading, loadMore])

  const item = (c: Conversation) => (
    <ConvItem key={c.conversation_id} c={c} active={props.activeId === c.conversation_id}
              onSelect={() => props.onSelect(c.conversation_id)} onPin={() => props.onPin(c)}
              onRename={(t) => props.onRename(c, t)} onAskDelete={() => setConfirm(c)} />
  )

  let lastGroup = ''
  return (
    <aside className={`sidebar ${isDm ? 'theme-dm' : 'theme-sm'}`}>
      <div className="brand">
        <button type="button" className="back" onClick={props.onSwitchPersona} title="Back to profiles"
                aria-label="Back to profiles"><BackIcon /></button>
        <span className="logo">◆</span>
        <div>
          <div className="brand-name">Retail Insights Copilot</div>
          <div className="brand-sub">Cascade Ridge Outfitters</div>
        </div>
      </div>

      <button type="button" className="new-chat" onClick={props.onNew}>＋ New chat</button>

      <div className="conv-list" ref={listRef}>
        {pinned.length > 0 && <div className="conv-group">Pinned</div>}
        {pinned.map(item)}
        {recent.map((c) => {
          const g = group(c)
          const header = g !== lastGroup ? <div className="conv-group">{g}</div> : null
          lastGroup = g
          return <div key={c.conversation_id}>{header}{item(c)}</div>
        })}
        <div ref={sentinel} className="sentinel">
          {loading && <span className="muted small">Loading…</span>}
          {!loading && !hasMore && recent.length + pinned.length > 0 && <span className="muted small">That's everything</span>}
          {!loading && recent.length + pinned.length === 0 && <span className="muted small">No conversations yet</span>}
        </div>
      </div>

      <div className="account">
        <span className={`account-avatar ${isDm ? 'dm' : 'sm'}`}>{initials(me.display_name)}</span>
        <div className="account-who">
          <div className="account-name">{me.display_name}</div>
          <div className="muted small">{me.personas[0]?.display_name} · {me.stores.map((s) => s.store_id).join(', ')}</div>
        </div>
      </div>

      {confirm && (
        <ConfirmDelete conv={confirm} onCancel={() => setConfirm(null)}
                       onConfirm={() => { props.onDelete(confirm); setConfirm(null) }} />
      )}
    </aside>
  )
}
