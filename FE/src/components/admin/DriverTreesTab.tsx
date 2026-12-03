import { useCallback, useEffect, useState } from 'react'
import { adminApi, ApiError } from '../../api'
import type { Diagnosis, DiagnosisNode, DriverTreeDetail, DriverTreeList, DriverTreeRow } from '../../types'
import { DiagnosisCard, TreeView } from '../Diagnosis'
import { CloseIcon } from '../Icons'
import { fmtDateTime, fmtInt } from './format'
import { useEscape } from './hooks'
import { PersonaChecks, Toggle } from './ModelsTab'
import { uc, w } from '../../usecase'

/*
 * KPI driver trees: the governed diagnosis blueprints the Diagnostic Analyst walks for why-questions. Admins see
 * each tree as a diagram, grant it to personas, switch it on or off, edit its definition (YAML, validated against
 * the schema, the SQL guard and a dry run of every query), and test-run it on chosen scope units and periods.
 */

const msg = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback)
const EVENT_LABEL: Record<string, string> = {
  seeded: 'Added from the repository', reseeded: 'Updated from the repository', edited: 'Definition edited',
  enabled: 'Enabled', disabled: 'Disabled', personas: 'Personas changed',
}

export function DriverTreesTab({ onOpenTurn }: { onOpenTurn: (messageId: string) => void }) {
  const [data, setData] = useState<DriverTreeList | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const load = useCallback(() => adminApi.driverTrees().then(setData).catch((e) => setError(msg(e, 'Could not load the driver trees.'))), [])
  useEffect(() => { load() }, [load])

  const toggle = async (t: DriverTreeRow, enabled: boolean) => {
    setBusy(t.tree_id); setError(null)
    try { await adminApi.setTreeEnabled(t.tree_id, enabled) } catch (e) { setError(msg(e, 'Could not change the tree.')) }
    finally { setBusy(null); load() }
  }
  const trees = data?.trees ?? []
  const personaName = (code: string) => data?.personas.find((p) => p.persona_code === code)?.display_name ?? code
  const runs = trees.reduce((n, t) => n + (t.runs ?? 0), 0)
  return (
    <div className="usage">
      <div className="stats">
        <div className="stat"><div className="stat-label">Driver trees</div><div className="stat-value">{fmtInt(trees.length)}</div>
          <div className="stat-sub">{trees.filter((t) => t.enabled).length} enabled for agents</div></div>
        <div className="stat"><div className="stat-label">KPIs covered</div>
          <div className="stat-value">{fmtInt(new Set(trees.filter((t) => t.enabled).flatMap((t) => t.kpi_codes)).size)}</div>
          <div className="stat-sub">why-questions about these are walked down a tree</div></div>
        <div className="stat"><div className="stat-label">Diagnoses run</div><div className="stat-value">{fmtInt(runs)}</div>
          <div className="stat-sub">{trees.reduce((n, t) => n + (t.errors ?? 0), 0) ? <span className="status-bad">{trees.reduce((n, t) => n + (t.errors ?? 0), 0)} failed</span> : 'none failed'}</div></div>
        <div className="stat"><div className="stat-label">Feedback on diagnoses</div>
          <div className="stat-value">👍 {fmtInt(trees.reduce((n, t) => n + (t.thumbs_up ?? 0), 0))} · 👎 {fmtInt(trees.reduce((n, t) => n + (t.thumbs_down ?? 0), 0))}</div>
          <div className="stat-sub">answers that used a driver tree</div></div>
      </div>
      <section className="card flush">
        <header className="card-head vq-head">
          <span className="muted small">A driver tree is how your organisation diagnoses a KPI: how it breaks down, which levers move each driver, where to look and when a move matters. The Diagnostic Analyst walks it the same way for every why-question. Trees are added from data/driver_trees and edited here.</span>
        </header>
        {error && <div className="admin-empty error-text">{error}</div>}
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr><th>Tree</th><th>KPIs</th><th>Personas</th><th className="num">Diagnoses</th><th>Last used</th><th>Enabled</th></tr></thead>
            <tbody>
              {trees.map((t) => (
                <tr key={t.tree_id} tabIndex={0} className={`clickable ${t.enabled ? '' : 'is-off'}`} onClick={() => setOpen(t.tree_id)}
                    onKeyDown={(e) => e.key === 'Enter' && setOpen(t.tree_id)}>
                  <td className="question-cell">
                    <div className="clamp"><strong>{t.name}</strong> <span className="muted small">v{t.version}</span>
                      <span className="origin-badge" title={t.origin === 'admin' ? 'Edited on this screen; reloading the repository files leaves it alone' : 'Follows its file in data/driver_trees'}>{t.origin === 'admin' ? 'edited' : 'from repo'}</span></div>
                    <div className="muted small clamp">{t.description}</div>
                  </td>
                  <td className="small">{t.kpi_codes.join(', ')}</td>
                  <td className="small">{t.personas.length ? t.personas.map(personaName).join(', ') : <span className="status-warn">nobody</span>}</td>
                  <td className="num">{fmtInt(t.runs)}{t.errors ? <div className="status-bad small">{t.errors} failed</div> : null}</td>
                  <td className="small nowrap">{t.last_used_at ? fmtDateTime(t.last_used_at) : <span className="muted">never</span>}</td>
                  <td><Toggle on={t.enabled} disabled={busy === t.tree_id} label={`${t.enabled ? 'Disable' : 'Enable'} ${t.name}`} onChange={(v) => toggle(t, v)} /></td>
                </tr>
              ))}
              {data && !trees.length && <tr><td colSpan={6} className="muted center">No driver trees yet. Add YAML files to data/driver_trees and run make db-app.</td></tr>}
            </tbody>
          </table>
        </div>
        {!data && !error && <div className="table-foot"><span className="muted small">Loading…</span></div>}
      </section>
      {open && data && <TreeDrawer treeId={open} list={data} onClose={() => setOpen(null)} onChanged={load}
                                   onOpenTurn={(id) => { setOpen(null); onOpenTurn(id) }} />}
    </div>
  )
}

function TreeDrawer({ treeId, list, onClose, onChanged, onOpenTurn }: {
  treeId: string; list: DriverTreeList; onClose: () => void; onChanged: () => void; onOpenTurn: (messageId: string) => void
}) {
  const [t, setT] = useState<DriverTreeDetail | null>(null)
  const [personas, setPersonas] = useState<string[]>([])
  const [yaml, setYaml] = useState('')
  const [outline, setOutline] = useState<DiagnosisNode[]>([])
  const [problems, setProblems] = useState<string[]>([])
  const [periods, setPeriods] = useState({ first: 1, last: 1 })
  const [baseline, setBaseline] = useState('default')
  const [units, setUnits] = useState('')
  const [result, setResult] = useState<Diagnosis | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  useEscape(onClose)

  const reload = useCallback(() => adminApi.driverTree(treeId).then((d) => {
    setT(d); setPersonas(d.personas); setYaml(d.yaml); setOutline(d.outline); setProblems([])
    return d
  }).catch((e) => setError(msg(e, 'Could not load the tree.'))), [treeId])
  useEffect(() => { reload() }, [reload])

  const run = async (label: string, fn: () => Promise<string | void>) => {
    setBusy(label); setError(null); setNote(null)
    try { const n = await fn(); if (n) setNote(n) } catch (e) { setError(msg(e, 'That did not work.')) } finally { setBusy(null) }
  }
  const validate = () => run('validate', async () => {
    const v = await adminApi.validateTree(yaml)
    setProblems(v.problems)
    if (v.outline.length) setOutline(v.outline)
    return v.ok ? 'Valid: the schema checks out and every query passes the SQL guard and a dry run.' : undefined
  })
  const save = () => run('save', async () => {
    const v = await adminApi.validateTree(yaml)
    setProblems(v.problems)
    if (!v.ok) return
    const r = await adminApi.saveTree(treeId, yaml)
    await reload(); onChanged()
    return `Saved as version ${r.version}. The next why-question uses it.`
  })
  const savePersonas = () => run('personas', async () => {
    await adminApi.setTreePersonas(treeId, personas)
    await reload(); onChanged()
    return personas.length ? 'Personas saved.' : 'No persona may use this tree now.'
  })
  const enable = (on: boolean) => run('enable', async () => {
    await adminApi.setTreeEnabled(treeId, on)
    await reload(); onChanged()
    return on ? 'Enabled: the Diagnostic Analyst uses it for the personas granted.' : 'Disabled: agents no longer see it.'
  })
  const test = () => run('test', async () => {
    setResult(await adminApi.testTree(treeId, { focus_first: periods.first, focus_last: periods.last, baseline,
                                                scope_ids: units.split(/[\s,]+/).filter(Boolean) }))
  })

  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="drawer trace-drawer" role="dialog" aria-modal="true" aria-labelledby="tree-title" onMouseDown={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div className="turn-head">
            <h2 id="tree-title" className="clamp">{t ? t.name : 'Loading…'}</h2>
            {t && <div className="muted small model-meta"><code>{t.tree_key}</code> · v{t.version} · {t.origin === 'admin' ? 'edited here' : 'from data/driver_trees'}
              {' '}· KPIs {t.kpi_codes.join(', ')} · {t.enabled ? <span className="status-ok">enabled</span> : <span className="muted">disabled</span>} · {fmtInt(t.runs)} diagnoses</div>}
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><CloseIcon /></button>
        </header>
        <div className="drawer-body vq-body">
          {error && <div className="notice notice-bad">{error}</div>}
          {note && <div className="notice notice-ok">{note}</div>}
          {!t && !error && <div className="muted">Loading…</div>}
          {t && (
            <>
              <div className="vq-actions">
                <button type="button" className={`btn ${t.enabled ? '' : 'primary'}`} onClick={() => enable(!t.enabled)} disabled={!!busy}>{t.enabled ? 'Disable' : 'Enable'}</button>
                <span className="muted small">{t.description}</span>
              </div>
              <section>
                <h4>Blueprint</h4>
                <p className="muted small">Click a node for its guidance. × and ÷ multiply or divide into the parent, + adds, mix / rate split a ratio by one dimension, ~ is an influence (evidence, with its expected effect).</p>
                {outline.length ? <TreeView nodes={outline} blueprint /> : <p className="muted">The definition doesn’t validate, so there is no diagram.</p>}
              </section>
              <div className="vq-grid">
                <div className="vq-form">
                  <div className="field">Personas that may use it <span className="muted">(none ticked = nobody)</span>
                    <PersonaChecks personas={list.personas} value={personas} onChange={setPersonas} />
                    <div><button type="button" className="btn" onClick={savePersonas} disabled={!!busy}>Save personas</button></div>
                  </div>
                  <label className="field">Definition (YAML) <span className="muted">(saving makes a new version; the repository file no longer overwrites it)</span>
                    <textarea className="dtree-yaml" value={yaml} onChange={(e) => setYaml(e.target.value)} spellCheck={false} />
                  </label>
                  {problems.length > 0 && <ul className="dtree-problems">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}
                  <div className="vq-actions">
                    <button type="button" className="btn" onClick={validate} disabled={!!busy}>{busy === 'validate' ? 'Checking…' : 'Validate'}</button>
                    <button type="button" className="btn primary" onClick={save} disabled={!!busy || yaml === t.yaml}>{busy === 'save' ? 'Saving…' : 'Save new version'}</button>
                    <button type="button" className="btn" onClick={() => { setYaml(t.yaml); setProblems([]); setOutline(t.outline) }} disabled={!!busy || yaml === t.yaml}>Revert</button>
                  </div>
                </div>
                <div className="vq-side">
                  <section>
                    <h4>Test run</h4>
                    <div className="vq-form">
                      <div className="inline-fields">
                        <label className="field">From {uc.words.period}<input type="number" value={periods.first} onChange={(e) => setPeriods({ ...periods, first: Number(e.target.value) })} /></label>
                        <label className="field">To {uc.words.period}<input type="number" value={periods.last} onChange={(e) => setPeriods({ ...periods, last: Number(e.target.value) })} /></label>
                      </div>
                      <label className="field">Compare with
                        <select value={baseline} onChange={(e) => setBaseline(e.target.value)}>
                          <option value="default">The tree’s default</option>
                          <option value="previous">The previous {uc.words.periods} (same length)</option>
                          <option value="rest">The rest of the data</option>
                          <option value="peers">The other {uc.words.units}, same {uc.words.periods}</option>
                        </select>
                      </label>
                      <label className="field">{w('units', true)} <span className="muted">(ids; blank = every {uc.words.unit})</span>
                        <input value={units} onChange={(e) => setUnits(e.target.value)} placeholder="ids, comma separated" /></label>
                      <div className="vq-actions"><button type="button" className="btn primary" onClick={test} disabled={!!busy}>{busy === 'test' ? 'Walking…' : 'Run'}</button>
                        <span className="muted small">Not recorded as usage.</span></div>
                    </div>
                  </section>
                  <section>
                    <h4>Change log</h4>
                    <ul className="model-notes">{t.events.map((e, i) => (
                      <li key={i}><span className="small">{EVENT_LABEL[e.action] ?? e.action}</span>
                        {e.detail?.version ? <span className="muted small"> · v{String(e.detail.version)}</span> : null}
                        {Array.isArray(e.detail?.personas) ? <span className="muted small"> · {(e.detail.personas as string[]).join(', ') || 'nobody'}</span> : null}
                        <span className="muted small"> · {fmtDateTime(e.created_at)}{e.actor ? ` · ${e.actor}` : ''}</span></li>))}</ul>
                  </section>
                  {t.recent_runs.length > 0 && (
                    <section>
                      <h4>Recent diagnoses</h4>
                      <ul className="model-notes">{t.recent_runs.map((r, i) => (
                        <li key={i}><button type="button" className="link-btn" disabled={!r.message_id} onClick={() => r.message_id && onOpenTurn(r.message_id)}>
                          {r.question ?? 'a question'}</button>
                          <span className="muted small"> · {r.username ?? ''} · {fmtDateTime(r.created_at)}{r.feedback_rating === 1 ? ' · 👍' : r.feedback_rating === -1 ? ' · 👎' : ''}</span></li>))}</ul>
                    </section>
                  )}
                </div>
              </div>
              {result && <DiagnosisCard diagnosis={result} title="Test run" />}
            </>
          )}
        </div>
      </aside>
    </div>
  )
}
