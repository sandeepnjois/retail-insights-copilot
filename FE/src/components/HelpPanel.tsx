import { useEffect, useState } from 'react'
import { api } from '../api'
import type { KpiDef, Me } from '../types'
import { CloseIcon } from './Icons'

const fmt = (v: number, unit: KpiDef['unit']) =>
  unit === 'percent' ? `${v}%` : unit === 'usd' ? `$${v.toLocaleString()}` : unit === 'bps' ? `${v} bps` : String(v)

/** Green / amber / red bands, worded by the KPI's direction. */
function bands(k: KpiDef, g: number, r: number): [string, string][] {
  return k.direction === 'higher_is_better'
    ? [['green', `≥ ${fmt(g, k.unit)}`], ['amber', `${fmt(r, k.unit)} – ${fmt(g, k.unit)}`], ['red', `< ${fmt(r, k.unit)}`]]
    : [['green', `≤ ${fmt(g, k.unit)}`], ['amber', `${fmt(g, k.unit)} – ${fmt(r, k.unit)}`], ['red', `> ${fmt(r, k.unit)}`]]
}

/** KPI guide: the signed-in persona's KPIs with definition, formula, targets and governing knowledge documents. */
export function HelpPanel({ me, onClose }: { me: Me; onClose: () => void }) {
  const [kpis, setKpis] = useState<KpiDef[] | null>(null)
  useEffect(() => { api.kpiDefinitions().then(setKpis).catch(() => setKpis([])) }, [])
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onClose])

  const groups: [string, KpiDef[]][] = [
    ['Your KPIs', (kpis ?? []).filter((k) => k.kpi_role === 'primary')],
    ['Driver KPIs', (kpis ?? []).filter((k) => k.kpi_role === 'driver')],
  ]

  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="drawer" role="dialog" aria-modal="true" aria-labelledby="help-title"
             onMouseDown={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div>
            <h2 id="help-title">KPI guide</h2>
            <div className="muted small">{me.personas[0]?.display_name} · {me.scope.map((s) => s.id).join(', ')}</div>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><CloseIcon /></button>
        </header>
        <div className="drawer-body">
          {kpis === null && <div className="muted">Loading…</div>}
          {groups.map(([label, list]) => list.length > 0 && (
            <section key={label} className="kpi-group">
              <h3>{label}</h3>
              {list.map((k) => (
                <article key={k.kpi_code} className="kpi-def">
                  <div className="kpi-def-head">
                    <span className="kpi-def-name">{k.kpi_name}</span>
                    <code className="kpi-code">{k.kpi_code}</code>
                  </div>
                  <p>{k.description}</p>
                  <dl>
                    <dt>Formula</dt>
                    <dd><code className="formula">{k.formula}</code></dd>
                    <dt>Target</dt>
                    <dd>
                      {k.targets.map((t) => (
                        <div key={t.scope_id ?? 'all'} className="bands">
                          {t.scope_id && <span className="band-scope">{t.scope_id}</span>}
                          {bands(k, t.green, t.red).map(([c, txt]) => (
                            <span key={c} className={`band band-${c}`}>{txt}</span>
                          ))}
                        </div>
                      ))}
                    </dd>
                    <dt>Data</dt>
                    <dd className="muted">{k.source_tables.join(', ')}</dd>
                    {k.knowledge_refs.length > 0 && <><dt>Standard</dt><dd>{k.knowledge_refs.join(', ')}</dd></>}
                  </dl>
                </article>
              ))}
            </section>
          ))}
        </div>
      </aside>
    </div>
  )
}
