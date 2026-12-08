/*
 * Admin: the verified-query review queue. Agent SQL behind liked answers or flagged by admins is reviewed,
 * parameterised and approved here, then reused by the Data Analyst.
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import { adminApi, ApiError } from '../../api'
import type {
  CheckResult, ParamType, QueryFields, QueryParam, VerifiedQuery, VerifiedQueryRow, VerifiedStats, VerifiedStatus,
} from '../../types'
import { DataTable } from '../DataTable'
import { CloseIcon } from '../Icons'
import { formatSql } from '../../sqlFormat'
import { SqlBlock, SqlEditor } from '../Sql'
import { fmtDateTime, fmtInt } from './format'
import { uc } from '../../usecase'

const STATUS_TABS: { id: VerifiedStatus; label: string }[] = [
  { id: 'candidate', label: 'Review queue' }, { id: 'approved', label: 'Approved' },
  { id: 'rejected', label: 'Rejected' }, { id: 'retired', label: 'Retired' },
]
const STATUS_LABEL: Record<VerifiedStatus, string> = { candidate: 'Candidate', approved: 'Verified', rejected: 'Rejected', retired: 'Retired' }
const TYPES: ParamType[] = ['text', 'integer', 'number', 'date', 'text_list']
type Personas = { persona_code: string; display_name: string }[]

const msg = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback)

export function VerifiedBadge({ status }: { status: VerifiedStatus }) {
  return <span className={`vq-status vq-${status}`}>{status === 'approved' ? '✓ ' : ''}{STATUS_LABEL[status]}</span>
}

/** Verified queries: agent SQL behind 👍 answers or flagged by admins, reviewed, parameterised and approved here. */
export function VerifiedTab({ onOpenTurn }: { onOpenTurn: (messageId: string) => void }) {
  const [status, setStatus] = useState<VerifiedStatus>('candidate')
  const [items, setItems] = useState<VerifiedQueryRow[]>([])
  const [stats, setStats] = useState<VerifiedStats | null>(null)
  const [personas, setPersonas] = useState<Personas>([])
  const [open, setOpen] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)

  const load = useCallback(() => {
    setLoading(true); setError(null)
    return adminApi.verifiedQueries(status)
      .then((r) => { setItems(r.items); setStats(r.stats); setPersonas(r.personas) })
      .catch((e) => setError(msg(e, 'Could not load verified queries.')))
      .finally(() => setLoading(false))
  }, [status])
  useEffect(() => { load() }, [load])

  const importLiked = async () => {
    setNote(null)
    try {
      const r = await adminApi.importLiked()
      setNote(r.created ? `Added ${r.created} new candidate${r.created > 1 ? 's' : ''} from 👍 answers.` : 'No new candidates: every 👍 answer with agent SQL is already here.')
      load()
    } catch (e) { setError(msg(e, 'Import failed.')) }
  }

  const c = stats?.counts
  return (
    <div className="usage">
      {stats && (
        <div className="stats">
          <div className="stat"><div className="stat-label">Waiting for review</div><div className="stat-value">{fmtInt(c?.candidate)}</div>
            <div className="stat-sub">from 👍 answers and admin flags</div></div>
          <div className="stat"><div className="stat-label">Verified queries</div><div className="stat-value">{fmtInt(c?.approved)}</div>
            <div className="stat-sub">{fmtInt(c?.retired)} retired · {fmtInt(c?.rejected)} rejected</div></div>
          <div className="stat"><div className="stat-label">Verified hit rate · {stats.days} days</div>
            <div className="stat-value">{stats.hit_rate == null ? '–' : `${Math.round(stats.hit_rate * 100)}%`}</div>
            <div className="stat-sub">{fmtInt(stats.verified_turns)} of {fmtInt(stats.data_turns)} Data Analyst answers</div></div>
          <div className="stat"><div className="stat-label">Feedback on verified answers</div>
            <div className="stat-value">👍 {fmtInt(stats.verified_thumbs_up)} · 👎 {fmtInt(stats.verified_thumbs_down)}</div>
            <div className="stat-sub">👎 here means a verified query needs another look</div></div>
        </div>
      )}
      <section className="card flush">
        <header className="card-head vq-head">
          <div className="seg" role="tablist" aria-label="Status">
            {STATUS_TABS.map((t) => (
              <button key={t.id} type="button" role="tab" aria-selected={status === t.id} className={status === t.id ? 'on' : ''}
                      onClick={() => setStatus(t.id)}>
                {t.label}{c ? ` (${c[t.id]})` : ''}
              </button>
            ))}
          </div>
          <span className="muted small">{note ?? 'A 👍 on an answer adds the agent SQL it cites. Flag any query from a turn’s audit log.'}</span>
          <button type="button" className="btn" onClick={importLiked}>Import 👍 answers</button>
        </header>
        {error && <div className="admin-empty error-text">{error}</div>}
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr>
              <th>Query</th><th>Evidence</th><th>Tables</th><th className="num">Uses</th><th>Feedback on uses</th><th>Updated</th>
            </tr></thead>
            <tbody>
              {items.map((q) => (
                <tr key={q.query_id} tabIndex={0} className="clickable" onClick={() => setOpen(q.query_id)}
                    onKeyDown={(e) => e.key === 'Enter' && setOpen(q.query_id)}>
                  <td className="question-cell">
                    <div className="clamp"><strong>{q.name ?? 'Unnamed'}</strong>{q.version > 0 && <span className="muted small"> · v{q.version}</span>}</div>
                    <div className="muted small clamp">{q.name ? q.description : `“${q.original_question ?? 'no question recorded'}”`}</div>
                  </td>
                  <td className="nowrap small">{q.upvotes > 0 && <>👍 {q.upvotes} </>}{q.flags > 0 && <>⚑ {q.flags}</>}</td>
                  <td className="small">{q.tables.map((t) => <code key={t}>{t.replace('tenant.', '')} </code>)}</td>
                  <td className="num">{fmtInt(q.uses)}</td>
                  <td className="small nowrap">{q.uses ? <>👍 {q.thumbs_up} · 👎 {q.thumbs_down}{q.errors > 0 && <span className="status-bad"> · {q.errors} errors</span>}</> : <span className="muted">–</span>}</td>
                  <td className="small nowrap">{fmtDateTime(q.updated_at)}{q.reviewed_by_name && <div className="muted">by {q.reviewed_by_name}</div>}</td>
                </tr>
              ))}
              {!loading && items.length === 0 && (
                <tr><td colSpan={6} className="muted center">
                  {status === 'candidate' ? 'Nothing to review. 👍 answers with agent-written SQL appear here.' : `No ${STATUS_LABEL[status].toLowerCase()} queries.`}
                </td></tr>
              )}
            </tbody>
          </table>
        </div>
        {loading && <div className="table-foot"><span className="muted small">Loading…</span></div>}
      </section>
      {open && <QueryEditor queryId={open} personas={personas} onClose={() => setOpen(null)} onChanged={load}
                            onOpenTurn={(id) => { setOpen(null); onOpenTurn(id) }} />}
    </div>
  )
}

type ParamRow = { name: string; type: ParamType; description: string; default: string }
const toRow = (p: QueryParam): ParamRow => ({
  name: p.name, type: p.type, description: p.description ?? '',
  default: p.default == null ? '' : Array.isArray(p.default) ? p.default.join(', ') : String(p.default),
})
const toParam = (r: ParamRow): QueryParam => ({ name: r.name.trim(), type: r.type, description: r.description, default: r.default.trim() || null })
// :name placeholders, not ::casts
const PLACEHOLDER = /(?<![:\w]):([a-z][a-z0-9_]*)/g

function QueryEditor({ queryId, personas, onClose, onChanged, onOpenTurn }: {
  queryId: string; personas: Personas; onClose: () => void; onChanged: () => void; onOpenTurn: (messageId: string) => void
}) {
  const [q, setQ] = useState<VerifiedQuery | null>(null)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [questions, setQuestions] = useState('')
  const [sql, setSql] = useState('')
  const [params, setParams] = useState<ParamRow[]>([])
  const [scopePersonas, setScopePersonas] = useState<string[]>([])
  const [values, setValues] = useState<Record<string, string>>({})
  const [reviewNote, setReviewNote] = useState('')
  const [result, setResult] = useState<CheckResult | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)

  const fill = (f: Partial<QueryFields>) => {
    if (f.name != null) setName(f.name)
    if (f.description != null) setDescription(f.description)
    if (f.questions) setQuestions(f.questions.join('\n'))
    if (f.sql_template != null) setSql(f.sql_template)
    if (f.parameters) setParams(f.parameters.map(toRow))
    if (f.personas) setScopePersonas(f.personas)
  }
  useEffect(() => {
    adminApi.verifiedQuery(queryId).then((v) => {
      setQ(v)
      fill({ ...v, name: v.name ?? '', description: v.description ?? '',
             // a fresh candidate's template is the agent's SQL as written (often one long line): lay it out
             sql_template: v.sql_template === v.original_sql ? formatSql(v.sql_template) : v.sql_template,
             questions: v.questions.length ? v.questions : v.original_question ? [v.original_question] : [] })
    }).catch((e) => setError(msg(e, 'Could not load the query.')))
  }, [queryId])

  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onClose])

  const fields = (): QueryFields => ({
    name: name.trim(), description: description.trim(), sql_template: sql, personas: scopePersonas,
    questions: questions.split('\n').map((s) => s.trim()).filter(Boolean), parameters: params.map(toParam),
  })
  const missing = useMemo(() => {
    const used = [...new Set([...sql.matchAll(PLACEHOLDER)].map((m) => m[1]))]
    return used.filter((n) => !params.some((p) => p.name.trim() === n))
  }, [sql, params])

  const run = async (label: string, fn: () => Promise<void>) => {
    setBusy(label); setError(null); setSaved(null)
    try { await fn() } catch (e) { setError(msg(e, 'That did not work.')) } finally { setBusy(null) }
  }
  const draft = () => run('draft', async () => {
    const d = await adminApi.draftQuery(queryId)
    fill({ ...d.draft, sql_template: formatSql(d.draft.sql_template) })
    setResult({ check: d.check })
    setSaved('Draft filled in from the LLM. Review it, test it, then approve.')
  })
  const test = () => run('test', async () => {
    const vals = Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim()))
    setResult(await adminApi.checkQuery(queryId, fields(), vals))
  })
  const save = () => run('save', async () => {
    const r = await adminApi.saveQuery(queryId, fields())
    setResult({ check: r.check }); setSaved('Draft saved.'); onChanged()
  })
  const approve = () => run('approve', async () => {
    const r = await adminApi.approveQuery(queryId, fields(), reviewNote)
    setSaved(`Approved as version ${r.version}. The Data Analyst can use it now.`)
    onChanged()
    setQ(await adminApi.verifiedQuery(queryId))
  })
  const move = (status: 'rejected' | 'retired' | 'candidate') => run(status, async () => {
    await adminApi.setQueryStatus(queryId, status, reviewNote)
    onChanged()
    setQ(await adminApi.verifiedQuery(queryId))
    setSaved(status === 'candidate' ? 'Back in the review queue.' : status === 'retired' ? 'Retired: agents no longer use it.' : 'Rejected.')
  })
  const setParam = (i: number, patch: Partial<ParamRow>) => setParams((ps) => ps.map((p, j) => (j === i ? { ...p, ...patch } : p)))
  const approved = q?.status === 'approved'
  const chk = result?.check

  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="drawer trace-drawer" role="dialog" aria-modal="true" aria-labelledby="vq-title" onMouseDown={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div className="turn-head">
            <h2 id="vq-title" className="clamp">{q ? (q.name ?? 'New verified query') : 'Loading…'}</h2>
            {q && (
              <div className="muted small">
                <VerifiedBadge status={q.status} />{q.version > 0 && <> · version {q.version}</>}
                {q.reviewed_at && <> · reviewed {fmtDateTime(q.reviewed_at)}{q.reviewed_by_name && ` by ${q.reviewed_by_name}`}</>}
                {' '}· {q.upvotes} 👍 · {q.flags} flagged · used {q.uses} time{q.uses === 1 ? '' : 's'}
              </div>
            )}
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><CloseIcon /></button>
        </header>
        <div className="drawer-body vq-body">
          {error && <div className="notice notice-bad">{error}</div>}
          {!q && !error && <div className="muted">Loading…</div>}
          {q && (
            <div className="vq-grid">
              <div className="vq-form">
                <div className="vq-actions">
                  <button type="button" className="btn" onClick={draft} disabled={!!busy}>{busy === 'draft' ? 'Drafting…' : '✨ Draft with AI'}</button>
                  <span className="muted small">Suggests a name, example questions and parameters from the original query.</span>
                </div>
                <label className="field">Name <span className="muted">(what the query returns)</span>
                  <input value={name} maxLength={160} onChange={(e) => setName(e.target.value)} placeholder="e.g. Out-of-stock rate by category" />
                </label>
                <label className="field">Description <span className="muted">(when an agent should use it)</span>
                  <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
                </label>
                <label className="field">Questions it answers <span className="muted">(one per line; agents find the query by these)</span>
                  <textarea rows={5} value={questions} onChange={(e) => setQuestions(e.target.value)} />
                </label>
                <div className="field">
                  <div className="vq-param-head">SQL template <span className="muted">(use :name for values users change; row-level security still applies)</span>
                    <button type="button" className="link-btn" onClick={() => setSql(formatSql(sql))}>Format</button>
                  </div>
                  <SqlEditor value={sql} onChange={setSql} rows={14} label="SQL template" />
                </div>
                <div className="field">
                  <div className="vq-param-head">Parameters
                    {missing.length > 0 && (
                      <button type="button" className="link-btn" onClick={() => setParams((ps) => [...ps, ...missing.map((n) => ({ name: n, type: 'text' as ParamType, description: '', default: '' }))])}>
                        Add {missing.map((m) => `:${m}`).join(', ')} from the SQL
                      </button>
                    )}
                    <button type="button" className="link-btn" onClick={() => setParams((ps) => [...ps, { name: '', type: 'text', description: '', default: '' }])}>+ Add</button>
                  </div>
                  {params.length > 0 ? (
                    <table className="data-table vq-params">
                      <thead><tr><th>Name</th><th>Type</th><th>Description</th><th>Default</th><th>Test value</th><th /></tr></thead>
                      <tbody>
                        {params.map((p, i) => (
                          <tr key={i}>
                            <td><input value={p.name} onChange={(e) => setParam(i, { name: e.target.value })} aria-label="Parameter name" /></td>
                            <td><select value={p.type} onChange={(e) => setParam(i, { type: e.target.value as ParamType })} aria-label="Type">
                              {TYPES.map((t) => <option key={t}>{t}</option>)}</select></td>
                            <td><input value={p.description} onChange={(e) => setParam(i, { description: e.target.value })} aria-label="Description" /></td>
                            <td><input value={p.default} onChange={(e) => setParam(i, { default: e.target.value })} aria-label="Default"
                                       placeholder={p.type === 'text_list' ? 'a, b' : 'required'} /></td>
                            <td><input value={values[p.name] ?? ''} onChange={(e) => setValues((v) => ({ ...v, [p.name]: e.target.value }))}
                                       aria-label="Test value" placeholder="default" /></td>
                            <td><button type="button" className="icon-btn" aria-label="Remove parameter" onClick={() => setParams((ps) => ps.filter((_, j) => j !== i))}><CloseIcon /></button></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : <span className="muted small">None: the query always answers the same fixed question.</span>}
                </div>
                <div className="field">Personas that may use it <span className="muted">(none ticked = everyone)</span>
                  <div className="vq-personas">
                    {personas.map((p) => (
                      <label key={p.persona_code} className="check-label">
                        <input type="checkbox" checked={scopePersonas.includes(p.persona_code)}
                               onChange={(e) => setScopePersonas((s) => (e.target.checked ? [...s, p.persona_code] : s.filter((x) => x !== p.persona_code)))} />
                        {p.display_name}
                      </label>
                    ))}
                  </div>
                </div>
                <label className="field">Review note <span className="muted">(optional, kept with the decision)</span>
                  <input value={reviewNote} maxLength={1000} onChange={(e) => setReviewNote(e.target.value)} />
                </label>
                {saved && <div className="notice notice-ok">{saved}</div>}
                <div className="vq-actions">
                  <button type="button" className="btn" onClick={test} disabled={!!busy}>{busy === 'test' ? 'Testing…' : 'Check & test run'}</button>
                  {!approved && <button type="button" className="btn" onClick={save} disabled={!!busy}>Save draft</button>}
                  <button type="button" className="btn primary" onClick={approve} disabled={!!busy}>
                    {approved ? `Save & approve as v${q.version + 1}` : 'Approve'}
                  </button>
                  <span className="vq-spacer" />
                  {q.status === 'candidate' && <button type="button" className="btn" onClick={() => move('rejected')} disabled={!!busy}>Reject</button>}
                  {approved && <button type="button" className="btn" onClick={() => move('retired')} disabled={!!busy}>Retire</button>}
                  {(q.status === 'rejected' || q.status === 'retired') && <button type="button" className="btn" onClick={() => move('candidate')} disabled={!!busy}>Reopen</button>}
                </div>
              </div>

              <div className="vq-side">
                {chk && (
                  <section>
                    <h4>Check</h4>
                    {chk.ok ? <div className="status status-ok">✓ Passes the SQL guard{chk.tables.length > 0 && ` · reads ${chk.tables.join(', ')}`}</div>
                      : <ul className="vq-msgs status-bad">{chk.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>}
                    {chk.warnings.length > 0 && <ul className="vq-msgs status-warn">{chk.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
                    {result?.run_error && <div className="error-text small">Test run: {result.run_error}</div>}
                    {result?.rows && (
                      <>
                        <p className="muted small">Test run as <strong>{result.scope?.username}</strong> ({result.scope?.persona}, {uc.words.units} {result.scope?.scope.join(', ')}):
                          {' '}{result.rows.length}{result.truncated ? '+' : ''} {result.rows.length === 1 && !result.truncated ? 'row' : 'rows'} in {result.duration_ms} ms</p>
                        <DataTable columns={result.columns ?? []} rows={result.rows} />
                        <details><summary className="small">SQL that ran</summary><SqlBlock sql={result.sql ?? ''} /></details>
                      </>
                    )}
                  </section>
                )}
                <section>
                  <h4>Where it came from</h4>
                  <ul className="vq-evidence">
                    {q.sources.map((s, i) => (
                      <li key={i}>
                        <div className="small">
                          {s.origin === 'feedback' ? <>👍 by <strong>{s.display_name}</strong></> : <>⚑ flagged by <strong>{s.added_by ?? 'an admin'}</strong> from {s.display_name}’s chat</>}
                          <span className="muted"> · {s.persona_name}{s.data_scope?.length ? ` · ${s.data_scope.join(', ')}` : ''} · {fmtDateTime(s.created_at)}</span>
                        </div>
                        {s.question && <div className="clamp">“{s.question}”</div>}
                        <button type="button" className="link-btn small" onClick={() => onOpenTurn(s.message_id)}>Open the turn ↗</button>
                      </li>
                    ))}
                    {q.sources.length === 0 && <li className="muted small">No evidence left (the 👍 was withdrawn).</li>}
                  </ul>
                  <details open><summary className="small">Original SQL, as the agent wrote it <span className="muted">(laid out for reading)</span></summary>
                    <SqlBlock sql={q.original_sql} /></details>
                </section>
                {q.recent_uses.length > 0 && (
                  <section>
                    <h4>Recent uses</h4>
                    <table className="data-table">
                      <thead><tr><th>When</th><th>User</th><th>Parameters</th><th className="num">Rows</th><th /></tr></thead>
                      <tbody>
                        {q.recent_uses.map((u, i) => (
                          <tr key={i} className={u.status !== 'success' ? 'is-error' : ''}>
                            <td className="nowrap small">{fmtDateTime(u.created_at)}</td>
                            <td className="small">{u.display_name}<div className="muted">{u.data_scope.join(', ')}</div></td>
                            <td className="small"><code>{u.parameters ? Object.entries(u.parameters).map(([k, v]) => `${k}=${Array.isArray(v) ? v.join('|') : v}`).join(' ') : 'defaults'}</code>
                              {u.error_message && <div className="error-text">{u.error_message}</div>}</td>
                            <td className="num">{u.row_count ?? ''}</td>
                            <td>{u.rating === 1 ? '👍' : u.rating === -1 ? '👎' : ''}
                              <button type="button" className="link-btn small" onClick={() => onOpenTurn(u.message_id)}> turn</button></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </section>
                )}
              </div>
            </div>
          )}
        </div>
      </aside>
    </div>
  )
}
