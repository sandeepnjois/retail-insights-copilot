/*
 * The governance screen for platform admins, with deep-linkable tabs: usage, agent traces, verified queries, the
 * model registry, driver trees and users.
 */
import { useEffect, useState } from 'react'
import { adminApi } from '../../api'
import type { AccountRow, AdminFilters, AdminUser } from '../../types'
import { AlertsTab } from './AlertsTab'
import { FilterBar } from './FilterBar'
import { DriverTreesTab } from './DriverTreesTab'
import { ModelsTab } from './ModelsTab'
import { rangeFor } from './format'
import { TracesTab } from './TracesTab'
import { UsageTab } from './UsageTab'
import { UsersTab } from './UsersTab'
import { VerifiedTab } from './VerifiedTab'
import { uc } from '../../usecase'

type Tab = 'usage' | 'traces' | 'verified' | 'models' | 'trees' | 'alerts' | 'users'

// Deep links: #/admin/usage, #/admin/traces, #/admin/traces/<assistant message id>, #/admin/verified, #/admin/models,
// #/admin/trees, #/admin/alerts
function fromHash(): { tab: Tab; turn: string | null } {
  const m = location.hash.match(/^#\/admin\/(usage|traces|verified|models|trees|alerts|users)(?:\/([\w-]+))?/)
  return { tab: (m?.[1] as Tab) ?? 'usage', turn: m?.[2] ?? null }
}

/** Governance screen for platform admins: usage, agent traces, verified queries, the model registry, driver trees, alerts and users. */
export function AdminView({ admin, onSignOut, onTryCopilot }: { admin: AdminUser; onSignOut: () => void; onTryCopilot: () => void }) {
  const [tab, setTab] = useState<Tab>(() => fromHash().tab)
  const [turn, setTurn] = useState<string | null>(() => fromHash().turn)
  const [filters, setFilters] = useState<AdminFilters>(() => ({ ...rangeFor('30d'), user: '', persona: '', only: '' }))
  const [users, setUsers] = useState<AccountRow[]>([])
  const loadUsers = () => adminApi.users().then(setUsers).catch(() => setUsers([]))

  useEffect(() => { loadUsers() }, [])
  useEffect(() => {
    history.replaceState(null, '', `#/admin/${tab}${tab === 'traces' && turn ? `/${turn}` : ''}`)
  }, [tab, turn])

  return (
    <div className="admin">
      <header className="admin-head">
        <div className="admin-brand">
          <span className="logo">◆</span>
          <div>
            <div className="brand-name">{uc.app_name}</div>
            <div className="brand-sub">Governance</div>
          </div>
        </div>
        <nav className="admin-tabs" role="tablist" aria-label="Admin sections">
          <button type="button" role="tab" aria-selected={tab === 'usage'} className={tab === 'usage' ? 'on' : ''}
                  onClick={() => setTab('usage')}>Usage</button>
          <button type="button" role="tab" aria-selected={tab === 'traces'} className={tab === 'traces' ? 'on' : ''}
                  onClick={() => setTab('traces')}>Agent traces</button>
          <button type="button" role="tab" aria-selected={tab === 'verified'} className={tab === 'verified' ? 'on' : ''}
                  onClick={() => setTab('verified')}>Verified queries</button>
          <button type="button" role="tab" aria-selected={tab === 'models'} className={tab === 'models' ? 'on' : ''}
                  onClick={() => setTab('models')}>Models</button>
          <button type="button" role="tab" aria-selected={tab === 'trees'} className={tab === 'trees' ? 'on' : ''}
                  onClick={() => setTab('trees')}>Driver trees</button>
          <button type="button" role="tab" aria-selected={tab === 'alerts'} className={tab === 'alerts' ? 'on' : ''}
                  onClick={() => setTab('alerts')}>Alerts</button>
          <button type="button" role="tab" aria-selected={tab === 'users'} className={tab === 'users' ? 'on' : ''}
                  onClick={() => setTab('users')}>Users</button>
        </nav>
        <div className="admin-who">
          <span className="small"><strong>{admin.display_name}</strong></span>
          <button type="button" className="btn btn-sm primary" onClick={onTryCopilot}>Try the copilot</button>
          <button type="button" className="btn btn-sm" onClick={onSignOut}>Sign out</button>
        </div>
      </header>
      {(tab === 'usage' || tab === 'traces') && <FilterBar value={filters} onChange={setFilters} users={users} showOnly={tab === 'traces'} />}
      <main className="admin-main">
        {tab === 'usage'
          ? <UsageTab filters={filters} onDrill={(p) => { setFilters((f) => ({ ...f, ...p })); setTab('traces') }} />
          : tab === 'traces' ? <TracesTab filters={filters} selected={turn} onSelect={setTurn} />
          : tab === 'verified' ? <VerifiedTab onOpenTurn={(id) => { setTurn(id); setTab('traces') }} />
          : tab === 'models' ? <ModelsTab onOpenTurn={(id) => { setTurn(id); setTab('traces') }} />
          : tab === 'trees' ? <DriverTreesTab onOpenTurn={(id) => { setTurn(id); setTab('traces') }} />
          : tab === 'alerts' ? <AlertsTab />
          : <UsersTab users={users} onChanged={loadUsers} />}
      </main>
    </div>
  )
}
