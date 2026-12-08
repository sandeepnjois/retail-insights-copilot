/*
 * The left sidebar: new chat, pinned and recent conversations (rename, pin, delete; older ones load on scroll),
 * the files library, guide and settings, the credits meter and the profile menu.
 */
import { useEffect, useRef, useState } from 'react'
import { NEW_CHAT_KEYS } from '../keys'
import { AccountAvatar } from './AccountAvatar'
import { CreditsMeter } from './Credits'
import type { Conversation, Me, UseCase } from '../types'
import { BackIcon, BellIcon, FilesIcon, InfoIcon, PaperclipIcon, PinIcon, PlusIcon, SettingsIcon, SidebarIcon } from './Icons'
import { uc } from '../usecase'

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
      {!!c.file_count && !editing && (
        <span className="files-mark" title={`${c.file_count} uploaded file${c.file_count > 1 ? 's' : ''} in this chat`}
              aria-label={`${c.file_count} uploaded file${c.file_count > 1 ? 's' : ''}`}>
          <PaperclipIcon size={13} />{c.file_count > 1 && <span className="files-count">{c.file_count}</span>}
        </span>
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
  onSignOut: () => void
  onSwitchRole?: () => void          // back to the role tiles (accounts using a profile)
  onAdmin?: () => void               // admins: back to the governance screen
  onHelp: () => void
  onGuide: () => void                // the guided tour
  guideNew?: boolean                 // first visit in this role: the Guide button invites a tour
  brand?: UseCase                    // the use case: the assistant's and the organisation's names
  onFiles: () => void
  onSettings: () => void
  onAlerts: () => void
  unread: number                     // notifications not read yet (the bell's badge)
  collapsed: boolean
  onToggleCollapse: () => void
}) {
  const { recent, pinned, hasMore, loading, loadMore, me } = props
  const listRef = useRef<HTMLDivElement>(null)
  const sentinel = useRef<HTMLDivElement>(null)
  const [confirm, setConfirm] = useState<Conversation | null>(null)
  const wide = me.scope.length > 1          // several scope units: the wide-scope colour tone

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

  const back = (
    <button type="button" className="icon-btn back" data-tour={props.onSwitchRole ? 'switch-role' : undefined}
            onClick={props.onSwitchRole ?? props.onSignOut}
            title={props.onSwitchRole ? 'Switch role' : 'Sign out'} aria-label={props.onSwitchRole ? 'Switch role' : 'Sign out'}>
      <BackIcon /></button>
  )
  const toggle = (
    <button type="button" className="icon-btn" onClick={props.onToggleCollapse}
            title={props.collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-label={props.collapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!props.collapsed}>
      <SidebarIcon />
    </button>
  )
  const help = (
    <button type="button" className="icon-btn" data-tour="role-guide" onClick={props.onHelp} title="About your role"
            aria-label="About your role: KPIs, data, documents and what you can ask">
      <InfoIcon size={17} />
    </button>
  )
  const settings = (
    <button type="button" className="icon-btn" data-tour="settings" onClick={props.onSettings} title="Settings" aria-label="Settings">
      <SettingsIcon />
    </button>
  )
  const files = (
    <button type="button" className="icon-btn" data-tour="files" onClick={props.onFiles} title="Your files" aria-label="Your files">
      <FilesIcon />
    </button>
  )
  const alerts = (
    <button type="button" className="icon-btn bell" onClick={props.onAlerts}
            title={props.unread ? `Alerts: ${props.unread} new notification${props.unread === 1 ? '' : 's'}` : 'Alerts'}
            aria-label={props.unread ? `Alerts, ${props.unread} unread` : 'Alerts'}>
      <BellIcon />
      {props.unread > 0 && <span className="bell-badge" aria-hidden>{props.unread > 99 ? '99+' : props.unread}</span>}
    </button>
  )
  const avatar = <AccountAvatar me={me} />

  if (props.collapsed) {
    return (
      <aside className={`sidebar is-collapsed ${wide ? 'theme-wide' : 'theme-narrow'}`}>
        <div className="rail">
          {back}
          {toggle}
          <button type="button" className="icon-btn" data-tour="new-chat" onClick={props.onNew} title={`New chat (${NEW_CHAT_KEYS})`} aria-label="New chat"
                  aria-keyshortcuts="Meta+Shift+O Control+Shift+O">
            <PlusIcon />
          </button>
          <div className="rail-spacer" />
          <button type="button" className={`icon-btn guide-rail ${props.guideNew ? 'is-new' : ''}`} data-tour="guide"
                  onClick={props.onGuide} title="Guide: a tour of what you can do" aria-label="Start the guided tour">?</button>
          {alerts}
          {files}
          {help}
          {settings}
          {avatar}
        </div>
      </aside>
    )
  }

  let lastGroup = ''
  return (
    <aside className={`sidebar ${wide ? 'theme-wide' : 'theme-narrow'}`}>
      <div className="brand">
        {back}
        <span className="logo">◆</span>
        <div className="brand-text">
          <div className="brand-name">{props.brand?.name ?? uc.app_name}</div>
          <div className="brand-sub">{props.brand?.organization ?? uc.organization}</div>
        </div>
        {toggle}
      </div>

      <button type="button" className="new-chat" data-tour="new-chat" onClick={props.onNew} title={`New chat (${NEW_CHAT_KEYS})`}
              aria-keyshortcuts="Meta+Shift+O Control+Shift+O">
        <PlusIcon size={15} /> New chat<kbd className="new-chat-keys" aria-hidden="true">{NEW_CHAT_KEYS}</kbd>
      </button>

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

      <button type="button" className={`guide-btn ${props.guideNew ? 'is-new' : ''}`} data-tour="guide" onClick={props.onGuide}
              title="A tour of what you can ask and do" aria-label="Start the guided tour">
        <span className="guide-btn-q" aria-hidden="true">?</span>Guide<span className="guide-btn-sub">Take the tour</span>
      </button>
      <CreditsMeter credits={me.credits} />
      <div className="account">
        {avatar}
        <div className="account-who">
          <div className="account-name">{me.display_name}</div>
          <div className="account-role">{me.personas[0]?.display_name}
            {props.onAdmin && <> · <button type="button" className="link-btn" onClick={props.onAdmin}>Admin</button></>}
            {' · '}<button type="button" className="link-btn" onClick={props.onSignOut}>Sign out</button>
          </div>
        </div>
        {alerts}
        {files}
        {help}
        {settings}
      </div>

      {confirm && (
        <ConfirmDelete conv={confirm} onCancel={() => setConfirm(null)}
                       onConfirm={() => { props.onDelete(confirm); setConfirm(null) }} />
      )}
    </aside>
  )
}
