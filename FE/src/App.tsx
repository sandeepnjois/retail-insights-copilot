/*
 * The app shell: decides what a visitor sees (public home page, sign-in, profile picker, the copilot or the admin
 * screen), holds the signed-in session and the person's settings, and returns to sign-in when the session ends.
 */
import { loadAgentNames } from './agents'
import { useCallback, useEffect, useRef, useState } from 'react'
import { alertsApi, api, authApi, UNAUTHORIZED } from './api'
import { ALERTS_CHANGED, OPEN_ALERTS, type OpenAlerts } from './alerts'
import { AdminView } from './components/admin/AdminView'
import { AlertsPanel } from './components/AlertsPanel'
import { ChatView } from './components/ChatView'
import { GuideTour } from './components/GuideTour'
import { Home } from './components/Home'
import { isNewChatKey } from './keys'
import { rememberDocTitles } from './docViewer'
import { legacyTourSeen, tourEntryKey } from './tour'
import { LibraryPanel } from './components/LibraryPanel'
import { ProfilePicker } from './components/ProfilePicker'
import { RoleGuide, type GuideTab } from './components/RoleGuide'
import { SignIn } from './components/SignIn'
import { SettingsPanel } from './components/SettingsPanel'
import { Sidebar } from './components/Sidebar'
import { settingsStore } from './settings'
import type { About, AlertEvent, AuthOptions, Conversation, Me, RoleGuide as Guide, TourState, Upload, Whoami } from './types'
import { uc } from './usecase'

const byRecency = (a: Conversation, b: Conversation) =>
  (b.last_message_at ?? b.created_at).localeCompare(a.last_message_at ?? a.created_at)

export default function App() {
  const [who, setWho] = useState<Whoami | null | undefined>(undefined)   // undefined = checking the session
  const [me, setMe] = useState<Me | null>(null)
  const [error, setError] = useState<string | null>(null)
  // The public home page: shown first to visitors; signed-in people reach it from the role tiles ("About")
  const [about, setAbout] = useState<About | null | undefined>(undefined)  // undefined = loading, null = unavailable
  const [authOptions, setAuthOptions] = useState<AuthOptions | null>(null)
  const [screen, setScreen] = useState<'home' | 'login' | 'signup'>(     // signed out: a chat link skips the home page
    () => (/^#\/(c|signin)\b/.test(location.hash) ? 'login' : 'home'))
  const [showAbout, setShowAbout] = useState(false)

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
  const [guideTab, setGuideTab] = useState<GuideTab | null>(null)    // "About your role" drawer
  const [guide, setGuide] = useState<Guide | null>(null)
  const [guideFailed, setGuideFailed] = useState(false)
  const [ask, setAsk] = useState<{ text: string; n: number } | null>(null)   // guide question -> composer
  const [tourRun, setTourRun] = useState(0)                                  // Guide button clicks
  const [tourDismissed, setTourDismissed] = useState<string | null>(null)    // "Not now" on this role entry
  const [filesOpen, setFilesOpen] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  // Alerts panel: open from the bell, an alert card, or a notification link (#/alerts or #/alerts/<event id>)
  const [alertsOpen, setAlertsOpen] = useState<OpenAlerts | null>(() => {
    const m = location.hash.match(/^#\/alerts(?:\/([\w-]+))?/)
    return m ? { tab: 'notifications', eventId: m[1] } : null
  })
  const [unread, setUnread] = useState(0)
  const [why, setWhy] = useState<{ question: string; eventId: string; n: number } | null>(null)   // "why did it fire?"
  const autoProfile = useRef(false)                       // the default profile opens once per page load
  const [pick, setPick] = useState<{ upload: Upload; n: number } | null>(null)   // library -> composer
  const [filesVersion, setFilesVersion] = useState(0)                           // refresh the library
  const [newChat, setNewChat] = useState(0)          // New chat (button or shortcut): the composer takes the focus
  const startNewChat = () => { setActiveId(null); setNewChat((n) => n + 1) }
  const toggleSidebar = () => setCollapsed((c) => {
    localStorage.setItem('ric.sidebar', c ? 'expanded' : 'collapsed')
    return !c
  })

  // Is there a signed-in session (HttpOnly cookie)? Any later 401 (expired session) returns to sign-in.
  useEffect(() => {
    authApi.whoami().then(setWho).catch((e) => {
      if (e.status === 401) setWho(null)
      else setError('Cannot reach the API. Start the backend: cd BE && uv run python scripts/run_backend.py')
    })
    authApi.about().then(setAbout).catch(() => setAbout(null))
    authApi.options().then(setAuthOptions).catch(() => setAuthOptions(null))
    const out = () => { setWho(null); setMe(null); setScreen('login') }   // the session ended: sign in again
    window.addEventListener(UNAUTHORIZED, out)
    return () => window.removeEventListener(UNAUTHORIZED, out)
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

  // The signed-in person's settings (theme, answers, voice) follow them to any screen
  useEffect(() => {
    if (who) settingsStore.load().catch(() => { /* keep the last known settings */ })
    if (who) loadAgentNames()     // agent display names, from their Agent Cards
  }, [who?.username])     // eslint-disable-line react-hooks/exhaustive-deps

  // Admins choose between the governance screen and trying the copilot like everyone else.
  const [adminView, setAdminView] = useState<'admin' | 'chat' | null>(null)
  const isAdmin = !!who?.roles.includes('platform_admin')
  const mode = adminView ?? (who?.acting ? 'chat' : 'admin')
  const showAdmin = isAdmin && mode === 'admin'
  // A chat needs a persona: the profile the account is using, or a seeded user's own
  const chatting = !!who && !showAdmin && (!!who.acting || who.has_persona)
  const user = chatting ? `${who!.username}|${who!.acting?.profile ?? ''}` : ''     // changes on every role switch

  // Settings > Start-up: open the default profile instead of the role tiles (once; "switch role" shows the tiles)
  useEffect(() => {
    if (!who || who.acting || who.has_persona || showAdmin || !who.default_profile || autoProfile.current) return
    autoProfile.current = true
    authApi.useProfile(who.default_profile).then(setWho).catch(() => { /* the picker stays */ })
  }, [who, showAdmin])

  // (Re)load identity + sessions whenever the account starts or switches a role
  useEffect(() => {
    if (!chatting) return
    setMe(null); setGuide(null); setGuideFailed(false); setRecent([]); setPinned([]); setCursor(null); setHasMore(true)
    api.startSession().then((m) => {
      setMe(m)
      api.guide().then((g) => { setGuide(g); rememberDocTitles(g.documents) }).catch(() => setGuideFailed(true))
    })
      .catch((e) => setError(e.message))
    api.conversations(null, 50, true).then((p) => setPinned(p.items)).catch(() => setPinned([]))
    loadMore(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user])

  // The guided-tour prompt: offered on the person's first few role entries (any role, counted per account on the
  // server) until they take the tour. A role entry counts once; a refresh of the same entry doesn't count again.
  const setTour = (tour: TourState) => setWho((w) => w && { ...w, tour })
  const markTour = (event: 'shown' | 'taken') => authApi.tour(event).then(setTour).catch(() => { /* offered again next time */ })
  useEffect(() => {
    const t = who?.tour
    if (!chatting || !who || !t || t.taken) return
    if (legacyTourSeen(who.username)) { markTour('taken'); return }
    if (!t.offer || sessionStorage.getItem(tourEntryKey(user))) return
    sessionStorage.setItem(tourEntryKey(user), '1')
    markTour('shown')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user])
  // New chat from anywhere on the chat screen: Cmd+Shift+O (Mac) / Ctrl+Shift+O
  useEffect(() => {
    if (!chatting) return
    const key = (e: KeyboardEvent) => {
      if (!isNewChatKey(e) || e.repeat) return
      e.preventDefault()
      startNewChat()
    }
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatting])

  const tourOffer = chatting && !!who?.tour && !who.tour.taken && !legacyTourSeen(who.username)
    && tourDismissed !== user && (who.tour.offer || !!sessionStorage.getItem(tourEntryKey(user)))
  const tourTaken = () => {
    if (who?.tour) setTour({ ...who.tour, taken: true, offer: false })
    markTour('taken')
  }

  // The bell: unread notifications, refreshed every minute and whenever alerts change in this tab
  const refreshUnread = useCallback(() => { alertsApi.unread().then((r) => setUnread(r.count)).catch(() => {}) }, [])
  useEffect(() => {
    if (!chatting) return
    refreshUnread()
    const t = setInterval(refreshUnread, 60_000)
    const open = (e: Event) => setAlertsOpen((e as CustomEvent<OpenAlerts>).detail ?? {})
    window.addEventListener(ALERTS_CHANGED, refreshUnread)
    window.addEventListener(OPEN_ALERTS, open)
    return () => { clearInterval(t); window.removeEventListener(ALERTS_CHANGED, refreshUnread); window.removeEventListener(OPEN_ALERTS, open) }
  }, [user, refreshUnread])     // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {             // a notification link has been handled: back to the chat's own address
    if (alertsOpen && location.hash.startsWith('#/alerts')) history.replaceState(null, '', activeId ? `#/c/${activeId}` : location.pathname)
  }, [alertsOpen])              // eslint-disable-line react-hooks/exhaustive-deps
  // "Why did this happen?": reopen the chat that explains it, or ask the copilot in a new chat (linked to it)
  const explain = async (ev: AlertEvent) => {
    setAlertsOpen(null)
    if (ev.conversation_id) { setActiveId(ev.conversation_id); return }
    const full = ev.question ? ev : await alertsApi.event(ev.event_id).catch(() => null)
    if (!full?.question) return
    setActiveId(null)
    setWhy((a) => ({ question: full.question!, eventId: ev.event_id, n: (a?.n ?? 0) + 1 }))
  }

  const signOut = () => {
    authApi.logout().catch(() => { /* the cookie is cleared or expires anyway */ })
    setWho(null); setMe(null); setActiveId(null); setRecent([]); setPinned([]); setAdminView(null)
    setScreen('home'); setShowAbout(false)
    settingsStore.reset(); autoProfile.current = false
  }
  // Back to the role tiles (the account keeps every workspace and its chats)
  const switchRole = () => {
    autoProfile.current = true
    setMe(null); setActiveId(null); setRecent([]); setPinned([])
    authApi.useProfile(null).then(setWho).catch((e) => setError(e.message))
  }
  const all = [...pinned, ...recent]
  const active = all.find((c) => c.conversation_id === activeId)
  const patch = (id: string, p: Partial<Conversation>) => {
    setPinned((l) => l.map((c) => (c.conversation_id === id ? { ...c, ...p } : c)))
    setRecent((l) => l.map((c) => (c.conversation_id === id ? { ...c, ...p } : c)))
  }

  if (error) return <div className="fatal"><h2>{about?.usecase.name || uc.app_name}</h2><p>{error}</p></div>
  if (who === undefined) return <div className="fatal muted">Loading…</div>
  if (!who) {
    if (screen === 'home' && about === undefined) return <div className="fatal muted">Loading…</div>
    if (screen === 'home' && about) return (
      <Home about={about} options={authOptions} onSignIn={() => setScreen('login')} onSignUp={() => setScreen('signup')} />
    )
    return <SignIn key={screen} initialMode={screen === 'signup' ? 'signup' : 'login'} onSignedIn={setWho}
                   brand={about?.usecase.name} onBack={about ? () => setScreen('home') : undefined} />
  }
  if (showAdmin) return <AdminView admin={who} onSignOut={signOut} onTryCopilot={() => setAdminView('chat')} />
  if (!chatting && showAbout && about) return (
    <Home about={about} options={authOptions} signedInAs={who.display_name}
          onStart={() => setShowAbout(false)} onSignOut={signOut} />
  )
  if (!chatting) return <ProfilePicker who={who} onPicked={setWho} onSignOut={signOut}
                                       onAdmin={isAdmin ? () => setAdminView('admin') : undefined}
                                       onAbout={about ? () => setShowAbout(true) : undefined} />
  if (!me) return <div className="fatal muted">Loading…</div>

  return (
    <div className={`app ${me.scope.length > 1 ? 'persona-wide' : 'persona-narrow'} ${collapsed ? 'sidebar-collapsed' : ''}`}>
      <Sidebar
        me={me} pinned={pinned} recent={recent} hasMore={hasMore} loading={loadingConvs}
        loadMore={() => loadMore()} activeId={activeId} onSelect={setActiveId} onNew={startNewChat}
        onSignOut={signOut}
        onSwitchRole={who.acting ? switchRole : undefined}
        onAdmin={isAdmin ? () => { setAdminView('admin'); setActiveId(null) } : undefined}
        onHelp={() => setGuideTab('overview')}
        onGuide={() => setTourRun((n) => n + 1)}
        guideNew={tourOffer}
        brand={guide?.usecase}
        onFiles={() => setFilesOpen(true)}
        onSettings={() => setSettingsOpen(true)}
        onAlerts={() => setAlertsOpen({})}
        unread={unread}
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
        focusKey={newChat}
        title={active?.title ?? null}
        onCreated={(c) => { setRecent((list) => [c, ...list]); setActiveId(c.conversation_id) }}
        onTitle={(id, title) => patch(id, { title })}
        onActivity={(id) => setRecent((list) => {
          const c = list.find((x) => x.conversation_id === id)
          return c ? [{ ...c, last_message_at: new Date().toISOString() }, ...list.filter((x) => x !== c)] : list
        })}
        pick={pick}
        prefill={ask}
        onFilesChanged={() => setFilesVersion((v) => v + 1)}
        onChatFiles={(id, n) => { if ((all.find((c) => c.conversation_id === id)?.file_count ?? 0) !== n) patch(id, { file_count: n }) }}
        onCredits={(credits) => setMe((m) => m && { ...m, credits })}
        ask={why}
      />
      {guideTab && (
        <RoleGuide me={me} guide={guide} failed={guideFailed} tab={guideTab} onClose={() => setGuideTab(null)}
                   onAsk={(q) => { setGuideTab(null); setActiveId(null); setAsk((a) => ({ text: q, n: (a?.n ?? 0) + 1 })) }} />
      )}
      <GuideTour key={user} me={me} guide={guide} run={tourRun} hint={tourOffer}
                 onTaken={tourTaken} onDismiss={() => setTourDismissed(user)}
                 onOpenGuide={setGuideTab} onNewChat={() => setActiveId(null)} />
      {settingsOpen && <SettingsPanel onClose={() => setSettingsOpen(false)} />}
      {alertsOpen && <AlertsPanel focus={alertsOpen} onClose={() => { setAlertsOpen(null); refreshUnread() }}
                                  onExplain={explain} onUnread={setUnread} />}
      {filesOpen && (
        <LibraryPanel refreshKey={filesVersion} onClose={() => setFilesOpen(false)}
                      onUse={(u) => { setPick((p) => ({ upload: u, n: (p?.n ?? 0) + 1 })); setFilesOpen(false) }}
                      onOpenChat={(id) => { setActiveId(id); setFilesOpen(false) }} />
      )}
    </div>
  )
}
