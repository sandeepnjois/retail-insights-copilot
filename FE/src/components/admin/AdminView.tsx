import { useEffect, useState } from 'react'
import { api } from '../../api'
import type { AdminFilters, AdminUser, DevUser } from '../../types'
import { FilterBar } from './FilterBar'
import { rangeFor } from './format'
import { TracesTab } from './TracesTab'
import { UsageTab } from './UsageTab'

type Tab = 'usage' | 'traces'

// Deep links: #/admin/usage, #/admin/traces, #/admin/traces/<assistant message id>
function fromHash(): { tab: Tab; turn: string | null } {
  const m = location.hash.match(/^#\/admin\/(usage|traces)(?:\/([\w-]+))?/)
  return { tab: (m?.[1] as Tab) ?? 'usage', turn: m?.[2] ?? null }
}

/** Governance screen for platform admins: usage dashboard and per-turn agent traces. */
export function AdminView({ admin, onSignOut }: { admin: AdminUser; onSignOut: () => void }) {
  const [tab, setTab] = useState<Tab>(() => fromHash().tab)
  const [turn, setTurn] = useState<string | null>(() => fromHash().turn)
  const [filters, setFilters] = useState<AdminFilters>(() => ({ ...rangeFor('30d'), user: '', persona: '', only: '' }))
  const [users, setUsers] = useState<DevUser[]>([])

  useEffect(() => { api.users().then(setUsers).catch(() => setUsers([])) }, [])
  useEffect(() => {
    history.replaceState(null, '', `#/admin/${tab}${tab === 'traces' && turn ? `/${turn}` : ''}`)
  }, [tab, turn])

  return (
    <div className="admin">
      <header className="admin-head">
        <div className="admin-brand">
          <span className="logo">◆</span>
          <div>
            <div className="brand-name">Retail Insights Copilot</div>
            <div className="brand-sub">Governance</div>
          </div>
        </div>
        <nav className="admin-tabs" role="tablist" aria-label="Admin sections">
          <button type="button" role="tab" aria-selected={tab === 'usage'} className={tab === 'usage' ? 'on' : ''}
                  onClick={() => setTab('usage')}>Usage</button>
          <button type="button" role="tab" aria-selected={tab === 'traces'} className={tab === 'traces' ? 'on' : ''}
                  onClick={() => setTab('traces')}>Agent traces</button>
        </nav>
        <div className="admin-who">
          <span className="small"><strong>{admin.display_name}</strong> <span className="muted">· {admin.roles.join(', ')}</span></span>
          <button type="button" className="btn" onClick={onSignOut}>Switch profile</button>
        </div>
      </header>
      <FilterBar value={filters} onChange={setFilters} users={users} showOnly={tab === 'traces'} />
      <main className="admin-main">
        {tab === 'usage'
          ? <UsageTab filters={filters} onDrill={(p) => { setFilters((f) => ({ ...f, ...p })); setTab('traces') }} />
          : <TracesTab filters={filters} selected={turn} onSelect={setTurn} />}
      </main>
    </div>
  )
}
