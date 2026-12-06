/*
 * The empty state of a new chat: a greeting, the person's KPIs at a glance and starter questions to pick from.
 */
import { useEffect, useState } from 'react'
import { api } from '../api'
import type { KpiCard, Me } from '../types'

const fmt = (v: number | null, unit: string) =>
  v == null ? '–' : unit === 'percent' ? `${v}%` : unit === 'usd' ? `$${v.toLocaleString()}` : String(v)

export function Welcome({ me, onPick }: { me: Me; onPick: (q: string) => void }) {
  const [kpis, setKpis] = useState<KpiCard[] | null>(null)
  useEffect(() => {
    let live = true
    api.kpis().then((k) => live && setKpis(k)).catch(() => live && setKpis([]))
    return () => { live = false }
  }, [me.username])
  const first = me.display_name.split(' ')[0]
  const scope = me.stores.length === 1 ? `${me.stores[0].store_id} ${me.stores[0].store_name}`
    : `${me.stores.length} stores in your district`

  return (
    <div className="welcome">
      <h1>Hi {first}, what do you want to know?</h1>
      <p className="muted">Ask about {scope}: performance, drivers, and what the SOPs require. Answers cite the
        exact tables and SOP sections they come from.</p>

      <div className="kpi-strip" data-tour="kpis">
        {kpis === null && [0, 1, 2].map((i) => <div key={i} className="kpi-card skeleton" />)}
        {kpis?.map((k) => (
          <div key={k.kpi_code} className={`kpi-card status-${(k.status ?? 'none').toLowerCase()}`}>
            <div className="kpi-name">{k.name}</div>
            <div className="kpi-value">{fmt(k.value, k.unit)}</div>
            <div className="kpi-meta">
              <span className="kpi-status">{k.status ?? 'n/a'}</span>
              <span className="muted">FY26 Q3{k.by_store.length > 1 ? ` · ${k.by_store.length} stores` : ''}</span>
            </div>
          </div>
        ))}
      </div>

      <div className="suggestions" data-tour="suggestions">
        {me.suggestions.map((s) => (
          <button key={s} type="button" className="suggestion" onClick={() => onPick(s)}>{s}</button>
        ))}
      </div>
    </div>
  )
}
