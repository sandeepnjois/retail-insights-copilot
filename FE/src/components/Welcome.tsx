/*
 * The empty state of a new chat: a greeting, the person's KPIs at a glance and starter questions to pick from.
 */
import { useEffect, useState } from 'react'
import { api } from '../api'
import type { KpiCard, Me } from '../types'
import { count, fill, money, uc } from '../usecase'

const fmt = (v: number | null, unit: string) =>
  v == null ? '–' : unit === 'percent' ? `${v}%` : unit === 'usd' ? money(v) : String(v)

export function Welcome({ me, onPick }: { me: Me; onPick: (q: string) => void }) {
  const [kpis, setKpis] = useState<KpiCard[] | null>(null)
  useEffect(() => {
    let live = true
    api.kpis().then((k) => live && setKpis(k)).catch(() => live && setKpis([]))
    return () => { live = false }
  }, [me.username])
  const first = me.display_name.split(' ')[0]
  const scope = me.scope.length === 1 ? `${me.scope[0].id} ${me.scope[0].name}`
    : `${count(me.scope.length)}${me.scope[0]?.group_name ? ` in ${me.scope[0].group_name}` : ''}`

  return (
    <div className="welcome">
      <h1>Hi {first}, what do you want to know?</h1>
      <p className="muted">{uc.welcome ? fill(uc.welcome, { scope })
        : `Ask about ${scope}: performance, drivers, and what the ${uc.words.knowledge} require. Answers cite the exact tables and sections they come from.`}</p>

      <div className="kpi-strip" data-tour="kpis">
        {kpis === null && [0, 1, 2].map((i) => <div key={i} className="kpi-card skeleton" />)}
        {kpis?.map((k) => (
          <div key={k.kpi_code} className={`kpi-card status-${(k.status ?? 'none').toLowerCase()}`}>
            <div className="kpi-name">{k.name}</div>
            <div className="kpi-value">{fmt(k.value, k.unit)}</div>
            <div className="kpi-meta">
              <span className="kpi-status">{k.status ?? 'n/a'}</span>
              <span className="muted">{uc.period_label ?? ''}{k.by_scope.length > 1 ? `${uc.period_label ? ' · ' : ''}${count(k.by_scope.length)}` : ''}</span>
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
