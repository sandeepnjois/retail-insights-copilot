import { useState } from 'react'
import type { DevUser } from '../types'

const initials = (name: string) => name.split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase()

/** Persona picker shown before entering the copilot (dev stand-in for SSO). */
export function Landing({ users, onEnter }: { users: DevUser[]; onEnter: (username: string) => void }) {
  const [selected, setSelected] = useState<string | null>(null)
  const district = users.filter((u) => u.data_scope_level === 'DISTRICT')
  const stores = users.filter((u) => u.data_scope_level !== 'DISTRICT')
  const chosen = users.find((u) => u.username === selected)

  const tile = (u: DevUser) => {
    const isDm = u.data_scope_level === 'DISTRICT'
    return (
      <button
        key={u.username}
        type="button"
        className={`persona-tile ${isDm ? 'tile-dm' : 'tile-sm'} ${selected === u.username ? 'is-selected' : ''}`}
        onClick={() => setSelected(u.username)}
        onDoubleClick={() => onEnter(u.username)}
        aria-pressed={selected === u.username}
      >
        <div className="tile-top">
          <span className="tile-avatar">{initials(u.display_name)}</span>
          <div className="tile-who">
            <div className="tile-name">{u.display_name}</div>
            <span className="tile-badge">{isDm ? '◫ District Manager' : '⌂ Store Manager'}</span>
          </div>
          <span className="tile-check" aria-hidden>✓</span>
        </div>

        <div className="tile-scope">
          {isDm ? (
            <>
              <div className="scope-line"><strong>{u.stores.length} stores</strong> · Puget Sound district ({u.district_id})</div>
              <div className="store-chips">
                {u.store_details.map((s) => <span key={s.store_id} className="store-chip">{s.store_id} {s.city}</span>)}
              </div>
            </>
          ) : (
            u.store_details.map((s) => (
              <div key={s.store_id} className="scope-line">
                <strong>{s.store_id} {s.store_name}</strong> · {s.store_format}, {s.city}
              </div>
            ))
          )}
        </div>

        <p className="tile-desc">{u.persona_description}</p>
        <div className="tile-kpis">
          {u.kpis.map((k) => <span key={k} className="kpi-chip">{k}</span>)}
        </div>
      </button>
    )
  }

  return (
    <div className="landing">
      <div className="landing-inner">
        <header className="landing-head">
          <span className="logo big">◆</span>
          <div>
            <h1>Retail Insights Copilot</h1>
            <p className="muted">Cascade Ridge Outfitters · ask your data and your SOPs, with sources</p>
          </div>
        </header>

        <h2 className="landing-title">Choose a persona to continue</h2>
        <p className="muted landing-sub">Each persona sees only its own stores (enforced by the database) and gets its
          own KPIs and SOPs.</p>

        <section className="persona-group">
          <div className="group-label"><span className="group-dot dm" /> District leadership · all stores</div>
          <div className="tiles tiles-dm">{district.map(tile)}</div>
        </section>
        <section className="persona-group">
          <div className="group-label"><span className="group-dot sm" /> Store leadership · one store each</div>
          <div className="tiles tiles-sm">{stores.map(tile)}</div>
        </section>

        <div className="landing-actions">
          <button type="button" className="enter" disabled={!chosen} onClick={() => chosen && onEnter(chosen.username)}>
            {chosen ? `Enter as ${chosen.display_name.split(' ')[0]} · ${chosen.persona_name}` : 'Select a persona'} →
          </button>
        </div>
      </div>
    </div>
  )
}
