import { useCallback, useEffect, useState } from 'react'
import { adminApi, api, getUser, setUser } from './api'
import { AdminView } from './components/admin/AdminView'
import { ChatView } from './components/ChatView'
import { HelpPanel } from './components/HelpPanel'
import { Landing } from './components/Landing'
import { LibraryPanel } from './components/LibraryPanel'
import { Sidebar } from './components/Sidebar'
import type { AdminUser, Conversation, DevUser, Me, Upload } from './types'

const byRecency = (a: Conversation, b: Conversation) =>
  (b.last_message_at ?? b.created_at).localeCompare(a.last_message_at ?? a.created_at)

export default function App() {
  const [users, setUsers] = useState<DevUser[] | null>(null)
  const [admins, setAdmins] = useState<AdminUser[] | null>(null)
  const [user, setUserState] = useState(getUser())
  const [me, setMe] = useState<Me | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [pinned, setPinned] = useState<Conversation[]>([])
  const [recent, setRecent] = useState<Conversation[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [hasMore, setHasMore] = useState(true)
  const [loadingConvs, setLoadingConvs] = useState(false)
  const [activeId, setActiveIdState] = useState<string | null>(() => location.hash.match(/^#\/c\/([\w-]+)/)?.[1] ?? null)
  const setActiveId = (id: string | null) => {          // deep link: #/c/<conversation id>
    setActiveIdState(id)
    history.replaceState(null, '', id ? `#/c/${id}` : location.pathname)
  }
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem('ric.sidebar') === 'collapsed')
  const [helpOpen, setHelpOpen] = useState(false)
  const [filesOpen, setFilesOpen] = useState(false)
  const [pick, setPick] = useState<{ upload: Upload; n: number } | null>(null)   // library -> composer
  const [filesVersion, setFilesVersion] = useState(0)                           // refresh the library
  const toggleSidebar = () => setCollapsed((c) => {
    localStorage.setItem('ric.sidebar', c ? 'expanded' : 'collapsed')
    return !c
  })

  useEffect(() => {
    Promise.all([api.users(), adminApi.admins().catch(() => [] as AdminUser[])]).then(([u, a]) => {
      setUsers(u); setAdmins(a)
      const known = [...u.map((x) => x.username), ...a.map((x) => x.username)]
      if (getUser() && !known.includes(getUser())) { setUser(''); setUserState('') }
    }).catch(() => setError('Cannot reach the API. Start the backend: cd BE && uv run python scripts/run_backend.py'))
  }, [])

  const loadMore = useCallback(async (reset = false) => {
    setLoadingConvs(true)
    try {
      const page = await api.conversations(reset ? null : cursor, 20, false)
      setRecent((c) => (reset ? page.items : [...c, ...page.items]))
      setCursor(page.next_cursor)
      setHasMore(!!page.next_cursor)
    } finally { setLoadingConvs(false) }
  }, [cursor])

  const admin = admins?.find((a) => a.username === user) ?? null

  // (Re)load identity + sessions whenever the signed-in persona changes (admins have no chat sessions)
  useEffect(() => {
    if (!user || admins === null || admins.some((a) => a.username === user)) return
    setMe(null); setRecent([]); setPinned([]); setCursor(null); setHasMore(true)
    api.startSession().then(setMe).catch((e) => setError(e.message))
    api.conversations(null, 50, true).then((p) => setPinned(p.items)).catch(() => setPinned([]))
    loadMore(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user, admins])

  const enter = (u: string) => { setUser(u); setUserState(u) }
  const signOut = () => {
    if (me) api.endSession().catch(() => { /* the context expires on its own */ })
    setUser(''); setUserState(''); setMe(null); setActiveId(null)
  }
  const all = [...pinned, ...recent]
  const active = all.find((c) => c.conversation_id === activeId)
  const patch = (id: string, p: Partial<Conversation>) => {
    setPinned((l) => l.map((c) => (c.conversation_id === id ? { ...c, ...p } : c)))
    setRecent((l) => l.map((c) => (c.conversation_id === id ? { ...c, ...p } : c)))
  }

  if (error) return <div className="fatal"><h2>Retail Insights Copilot</h2><p>{error}</p></div>
  if (!users || !admins) return <div className="fatal muted">Loading…</div>
  if (!user) return <Landing users={users} admins={admins} onEnter={enter} />
  if (admin) return <AdminView admin={admin} onSignOut={signOut} />
  if (!me) return <div className="fatal muted">Loading…</div>

  return (
    <div className={`app ${me.access_level === 'DISTRICT' ? 'persona-dm' : 'persona-sm'} ${collapsed ? 'sidebar-collapsed' : ''}`}>
      <Sidebar
        me={me} pinned={pinned} recent={recent} hasMore={hasMore} loading={loadingConvs}
        loadMore={() => loadMore()} activeId={activeId} onSelect={setActiveId} onNew={() => setActiveId(null)}
        onSwitchPersona={signOut}
        onHelp={() => setHelpOpen(true)}
        onFiles={() => setFilesOpen(true)}
        collapsed={collapsed}
        onToggleCollapse={toggleSidebar}
        onPin={async (c) => {
          const next = !c.is_pinned
          await api.pinConversation(c.conversation_id, next)
          const moved = { ...c, is_pinned: next }
          if (next) { setRecent((l) => l.filter((x) => x.conversation_id !== c.conversation_id)); setPinned((l) => [moved, ...l]) }
          else { setPinned((l) => l.filter((x) => x.conversation_id !== c.conversation_id)); setRecent((l) => [moved, ...l].sort(byRecency)) }
        }}
        onRename={async (c, title) => {
          patch(c.conversation_id, { title })                 // optimistic
          await api.renameConversation(c.conversation_id, title).catch(() => patch(c.conversation_id, { title: c.title }))
        }}
        onDelete={async (c) => {
          await api.deleteConversation(c.conversation_id)
          setPinned((l) => l.filter((x) => x.conversation_id !== c.conversation_id))
          setRecent((l) => l.filter((x) => x.conversation_id !== c.conversation_id))
          if (c.conversation_id === activeId) setActiveId(null)
        }}
      />
      <ChatView
        key={user}
        me={me}
        conversationId={activeId}
        title={active?.title ?? null}
        onCreated={(c) => { setRecent((list) => [c, ...list]); setActiveId(c.conversation_id) }}
        onTitle={(id, title) => patch(id, { title })}
        onActivity={(id) => setRecent((list) => {
          const c = list.find((x) => x.conversation_id === id)
          return c ? [{ ...c, last_message_at: new Date().toISOString() }, ...list.filter((x) => x !== c)] : list
        })}
        pick={pick}
        onFilesChanged={() => setFilesVersion((v) => v + 1)}
        onChatFiles={(id, n) => { if ((all.find((c) => c.conversation_id === id)?.file_count ?? 0) !== n) patch(id, { file_count: n }) }}
      />
      {helpOpen && <HelpPanel me={me} onClose={() => setHelpOpen(false)} />}
      {filesOpen && (
        <LibraryPanel refreshKey={filesVersion} onClose={() => setFilesOpen(false)}
                      onUse={(u) => { setPick((p) => ({ upload: u, n: (p?.n ?? 0) + 1 })); setFilesOpen(false) }}
                      onOpenChat={(id) => { setActiveId(id); setFilesOpen(false) }} />
      )}
    </div>
  )
}
