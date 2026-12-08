/*
 * "About your role": everything a person can see, ask and do in their role, read from the API (KPIs with live
 * status, the data they can query, the documents they can read, example questions, what is out of bounds).
 */
import { useEffect, useState } from 'react'
import { api } from '../api'
import type { GuideDocument, KpiCard, KpiDef, Me, RoleGuide as Guide, TablePreview } from '../types'
import { CloseIcon } from './Icons'
import { Markdown } from './Markdown'

export type GuideTab = 'overview' | 'ask' | 'kpis' | 'data' | 'docs'

const fmt = (v: number, unit: string) =>
  unit === 'percent' ? `${v}%` : unit === 'usd' ? `$${v.toLocaleString()}` : unit === 'bps' ? `${v} bps` : String(v)

/** Green / amber / red bands, worded by the KPI's direction. */
function bands(k: KpiDef, g: number, r: number): [string, string][] {
  return k.direction === 'higher_is_better'
    ? [['green', `≥ ${fmt(g, k.unit)}`], ['amber', `${fmt(r, k.unit)} – ${fmt(g, k.unit)}`], ['red', `< ${fmt(r, k.unit)}`]]
    : [['green', `≤ ${fmt(g, k.unit)}`], ['amber', `${fmt(g, k.unit)} – ${fmt(r, k.unit)}`], ['red', `> ${fmt(r, k.unit)}`]]
}

const plural = (word: string) => (/s$/i.test(word) ? word : `${word}s`)

/** "About your role": everything a person can see, ask and do in this role, read from the API (use-case profile,
 *  persona, Agent Cards, KPI catalog, data catalog, knowledge documents, model and driver-tree registries). Example
 *  questions are clickable: they open a new chat with the question in the composer. */
export function RoleGuide({ me, guide, failed, tab: initial = 'overview', onClose, onAsk }: {
  me: Me; guide: Guide | null; failed?: boolean; tab?: GuideTab; onClose: () => void; onAsk: (q: string) => void
}) {
  const [tab, setTab] = useState<GuideTab>(initial)
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onClose])

  const docsLabel = guide ? plural(guide.knowledge.short) : 'Documents'
  const tabs: [GuideTab, string][] = [['overview', 'Overview'], ['ask', 'What you can ask'], ['kpis', 'KPIs'],
                                      ['data', 'Data'], ['docs', docsLabel]]
  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="drawer role-guide" role="dialog" aria-modal="true" aria-labelledby="guide-title"
             onMouseDown={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div>
            <h2 id="guide-title">About your role</h2>
            <div className="muted small">{guide?.persona.name ?? me.personas[0]?.display_name} · {guide?.scope.label}</div>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><CloseIcon /></button>
        </header>
        <nav className="drawer-tabs" role="tablist">
          {tabs.map(([k, label]) => (
            <button key={k} type="button" role="tab" aria-selected={tab === k} className={tab === k ? 'on' : ''}
                    onClick={() => setTab(k)}>{label}</button>
          ))}
        </nav>
        <div className="drawer-body">
          {!guide && tab !== 'kpis' && (failed
            ? <div className="muted">The role guide isn't available right now. Your KPIs are under the KPIs tab.</div>
            : <div className="muted">Loading…</div>)}
          {guide && tab === 'overview' && <Overview guide={guide} onAsk={onAsk} />}
          {guide && tab === 'ask' && <Ask guide={guide} onAsk={onAsk} />}
          {tab === 'kpis' && <Kpis />}
          {guide && tab === 'data' && <Data guide={guide} />}
          {guide && tab === 'docs' && <Docs guide={guide} />}
        </div>
      </aside>
    </div>
  )
}

function Questions({ items, onAsk }: { items: string[]; onAsk: (q: string) => void }) {
  return (
    <div className="guide-questions">
      {items.map((q) => (
        <button key={q} type="button" className="guide-q" onClick={() => onAsk(q)} title="Ask this in a new chat">{q}</button>
      ))}
    </div>
  )
}

function Overview({ guide, onAsk }: { guide: Guide; onAsk: (q: string) => void }) {
  const unit = guide.scope.unit
  return (
    <>
      <section className="guide-sec">
        <p className="guide-lead">{guide.persona.description}</p>
        <dl className="guide-facts">
          <dt>Your {unit}</dt>
          <dd>{guide.scope.items.map((i) => <span key={i.id} className="guide-chip">{i.id} {i.name}</span>)}</dd>
          <dt>Data</dt><dd>{guide.data_period}</dd>
          {guide.data_topics && <><dt>Topics</dt><dd>{guide.data_topics}</dd></>}
          {guide.persona.review_cadence && <><dt>Rhythm</dt><dd>{guide.persona.review_cadence}</dd></>}
        </dl>
      </section>
      {guide.starter_questions.length > 0 && (
        <section className="guide-sec">
          <h3>Try these first</h3>
          <Questions items={guide.starter_questions} onAsk={onAsk} />
        </section>
      )}
      {guide.persona.tips.length > 0 && (
        <section className="guide-sec">
          <h3>Tips</h3>
          <ul className="guide-list">{guide.persona.tips.map((t) => <li key={t}>{t}</li>)}</ul>
        </section>
      )}
      <section className="guide-sec">
        <h3>Outside what you can ask</h3>
        <ul className="guide-list">
          <li>Data for {unit} outside your access: answers only cover {guide.scope.label}.</li>
          {guide.out_of_scope && <li>{guide.out_of_scope.charAt(0).toUpperCase() + guide.out_of_scope.slice(1)}.</li>}
          <li>Actions outside the chat, such as sending emails or changing records. The copilot can write a summary or
            a file for you to send.</li>
        </ul>
      </section>
    </>
  )
}

function Ask({ guide, onAsk }: { guide: Guide; onAsk: (q: string) => void }) {
  return (
    <>
      <p className="muted small guide-note">Ask in plain language; the copilot picks the right specialist. Click a
        question to try it.</p>
      {guide.capabilities.map((c) => (
        <section key={c.key} className="guide-cap">
          <div className="guide-cap-head"><span className={`guide-dot agent-${c.key}`} />{c.name}</div>
          <p>{c.description}</p>
          {c.key === 'scenario_analyst' && guide.models.length > 0 && (
            <ul className="guide-list compact">{guide.models.map((m) => <li key={m.name}><strong>{m.name}</strong> ({m.kind})</li>)}</ul>
          )}
          {c.key === 'diagnostic_analyst' && guide.trees.length > 0 && (
            <ul className="guide-list compact">{guide.trees.map((t) => <li key={t.name}>{t.name}</li>)}</ul>
          )}
          {c.examples.length > 0 && <Questions items={c.examples} onAsk={onAsk} />}
        </section>
      ))}
    </>
  )
}

function Kpis() {
  const [defs, setDefs] = useState<KpiDef[] | null>(null)
  const [cards, setCards] = useState<KpiCard[]>([])
  useEffect(() => {
    api.kpiDefinitions().then(setDefs).catch(() => setDefs([]))
    api.kpis().then(setCards).catch(() => setCards([]))
  }, [])
  if (!defs) return <div className="muted">Loading…</div>
  const now = Object.fromEntries(cards.map((c) => [c.kpi_code, c]))
  const groups: [string, KpiDef[]][] = [['Your KPIs', defs.filter((k) => k.kpi_role === 'primary')],
                                        ['Drivers', defs.filter((k) => k.kpi_role !== 'primary')]]
  return (
    <>
      {groups.map(([label, list]) => list.length > 0 && (
        <section key={label} className="kpi-group">
          <h3>{label}</h3>
          {list.map((k) => {
            const c = now[k.kpi_code]
            return (
              <article key={k.kpi_code} className="kpi-def">
                <div className="kpi-def-head">
                  <span className="kpi-def-name">{k.kpi_name}</span>
                  <span className="kpi-def-now">
                    {c && c.value != null && (
                      <span className={`kpi-now status-${(c.status ?? 'none').toLowerCase()}`}
                            title="Current value for the whole data period">{fmt(c.value, c.unit)} · {c.status ?? 'n/a'}</span>
                    )}
                    <code className="kpi-code">{k.kpi_code}</code>
                  </span>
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
                        {bands(k, t.green, t.red).map(([col, txt]) => (
                          <span key={col} className={`band band-${col}`}>{txt}</span>
                        ))}
                      </div>
                    ))}
                  </dd>
                  <dt>Data</dt>
                  <dd className="muted">{k.source_tables.join(', ')}</dd>
                  {k.knowledge_refs.length > 0 && <><dt>Standard</dt><dd>{k.knowledge_refs.join(', ')}</dd></>}
                </dl>
              </article>
            )
          })}
        </section>
      ))}
    </>
  )
}

function Data({ guide }: { guide: Guide }) {
  const [open, setOpen] = useState<string | null>(null)
  const [preview, setPreview] = useState<Record<string, TablePreview | 'loading' | 'error'>>({})
  const load = (t: string) => {
    setPreview((p) => ({ ...p, [t]: 'loading' }))
    api.guideData(t).then((d) => setPreview((p) => ({ ...p, [t]: d }))).catch(() => setPreview((p) => ({ ...p, [t]: 'error' })))
  }
  return (
    <>
      <p className="muted small guide-note">The tables the copilot queries for you. Rows are limited to
        {' '}{guide.scope.label}; you never need to write SQL.</p>
      {guide.tables.map((t) => {
        const pv = preview[t.name]
        return (
          <section key={t.name} className={`guide-table ${open === t.name ? 'is-open' : ''}`}>
            <button type="button" className="guide-table-head" aria-expanded={open === t.name}
                    onClick={() => setOpen(open === t.name ? null : t.name)}>
              <code>{t.name}</code><span className="muted">{t.description}</span>
              <span className="guide-caret" aria-hidden="true">{open === t.name ? '−' : '+'}</span>
            </button>
            {open === t.name && (
              <div className="guide-table-body">
                <table className="guide-cols">
                  <tbody>
                    {t.columns.map((c) => (
                      <tr key={c.name}><td><code>{c.name}</code></td><td className="muted">{c.description || c.type}</td></tr>
                    ))}
                  </tbody>
                </table>
                {!pv && <button type="button" className="btn btn-sm" onClick={() => load(t.name)}>Preview rows</button>}
                {pv === 'loading' && <div className="muted small">Loading rows…</div>}
                {pv === 'error' && <div className="error-text small">Could not load a preview.</div>}
                {pv && typeof pv === 'object' && (
                  <div className="guide-preview">
                    <div className="muted small">First {pv.rows.length === 1 ? "row" : `${pv.rows.length} rows`}</div>
                    <div className="guide-preview-scroll">
                      <table>
                        <thead><tr>{pv.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                        <tbody>
                          {pv.rows.map((r, i) => (
                            <tr key={i}>{pv.columns.map((c) => <td key={c}>{r[c] == null ? '' : String(r[c])}</td>)}</tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            )}
          </section>
        )
      })}
    </>
  )
}

function Docs({ guide }: { guide: Guide }) {
  const [reading, setReading] = useState<GuideDocument | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const open = (id: string) => {
    setBusy(id); setError(null)
    api.guideDocument(id).then(setReading).catch((e) => setError(e.message)).finally(() => setBusy(null))
  }
  if (reading) {
    return (
      <div className="guide-doc">
        <button type="button" className="link-btn" onClick={() => setReading(null)}>← All {plural(guide.knowledge.short)}</button>
        <h3 className="guide-doc-title">{reading.id} · {reading.title}</h3>
        <div className="muted small">{[reading.version && `Version ${reading.version}`, reading.effective_date && `effective ${reading.effective_date}`,
                                       reading.owner].filter(Boolean).join(' · ')}</div>
        {reading.sections.map((s) => <div key={s.section} className="guide-doc-sec"><Markdown text={s.content} /></div>)}
      </div>
    )
  }
  return (
    <>
      <p className="muted small guide-note">The {guide.knowledge.name} your role can read. Answers cite them by
        section; open one to read it in full.</p>
      {error && <div className="error-text small">{error}</div>}
      {guide.documents.map((d) => (
        <article key={d.id} className="guide-docrow">
          <div className="guide-docrow-head">
            <div><code className="kpi-code">{d.id}</code> <strong>{d.title}</strong></div>
            <button type="button" className="btn btn-sm" disabled={!!busy} onClick={() => open(d.id)}>
              {busy === d.id ? 'Opening…' : 'Read'}</button>
          </div>
          <div className="muted small">
            {[d.version && `v${d.version}`, d.owner, d.related_kpis.length ? `KPIs ${d.related_kpis.join(', ')}` : '']
              .filter(Boolean).join(' · ')}
          </div>
          <div className="guide-sections">
            {d.sections.filter((s) => !String(s.section).includes('.')).map((s) => (
              <span key={s.section} className="guide-chip">{s.section}. {s.title}</span>
            ))}
          </div>
        </article>
      ))}
    </>
  )
}
