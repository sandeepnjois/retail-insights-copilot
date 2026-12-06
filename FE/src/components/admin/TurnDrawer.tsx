/*
 * Admin: one chat turn in full: the MLflow trace (span waterfall and details), the answer, the tool-call audit,
 * and proposing agent SQL as a verified query.
 */
import { useAgentNames } from '../../agents'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { adminApi, ApiError } from '../../api'
import type { AuditCall, TurnDetail } from '../../types'
import { CloseIcon } from '../Icons'
import { Markdown } from '../Markdown'
import { fmtDateTime, fmtInt, fmtMs, pretty } from './format'
import { SpanDetail } from './SpanDetail'
import { SpanTree } from './SpanTree'
import { SqlBlock } from '../Sql'
import { VerifiedBadge } from './VerifiedTab'

type Tab = 'trace' | 'answer' | 'audit'

const TRACE_NOTE: Record<TurnDetail['trace_status'], string> = {
  ok: '',
  pending: 'The trace is still being written to MLflow (spans are exported in the background).',
  untraced: 'This turn ran before tracing was enabled (or with tracing off). The audit log below still shows every tool call.',
  tracing_off: 'Tracing is off in this API process, so the trace cannot be loaded. Start MLflow and restart the backend.',
  unavailable: 'MLflow could not be reached.',
}

/** One chat turn in full: the MLflow trace (span waterfall + span details), the answer, and the tool-call audit. */
export function TurnDrawer({ messageId, onClose }: { messageId: string; onClose: () => void }) {
  const agentName = useAgentNames()
  const [turn, setTurn] = useState<TurnDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('trace')
  const [span, setSpan] = useState<string | null>(null)

  const load = useCallback(() => {
    setError(null)
    return adminApi.turn(messageId).then((t) => {
      setTurn(t)
      if (!t.trace) setTab((x) => (x === 'trace' ? 'audit' : x))
      else { setTab('trace'); setSpan((s) => s ?? t.trace!.spans.find((x) => !x.parent_id)?.span_id ?? null) }
      return t
    }).catch((e) => { setError(e.message); return null })
  }, [messageId])

  useEffect(() => {
    setTurn(null); setSpan(null)
    let timer: number | undefined
    load().then((t) => {   // spans of remote services can land a moment after the turn: retry once
      if (t?.trace_status === 'pending') timer = window.setTimeout(load, 3000)
    })
    return () => window.clearTimeout(timer)
  }, [load])

  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onClose])

  const selected = useMemo(() => turn?.trace?.spans.find((s) => s.span_id === span) ?? null, [turn, span])
  const tr = turn?.trace

  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="drawer trace-drawer" role="dialog" aria-modal="true" aria-labelledby="turn-title"
             onMouseDown={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div className="turn-head">
            <h2 id="turn-title" className="clamp">{turn?.question ?? 'Loading…'}</h2>
            {turn && (
              <div className="muted small">
                {turn.display_name} · {turn.persona_name} · {fmtDateTime(turn.asked_at)} · {fmtMs(turn.latency_ms)}
                {tr && <> · {fmtInt(tr.token_usage.total_tokens)} tokens in {tr.token_usage.llm_calls} LLM calls · {tr.spans.length} spans
                  across {tr.services.length} services</>}
              </div>
            )}
            {turn && (
              <div className="turn-links small">
                {turn.mlflow_url && <a href={turn.mlflow_url} target="_blank" rel="noreferrer">Open trace in MLflow ↗</a>}
                {turn.mlflow_session_url && <a href={turn.mlflow_session_url} target="_blank" rel="noreferrer">Whole conversation in MLflow ↗</a>}
                <span className="muted">message <code>{turn.message_id}</code></span>
              </div>
            )}
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><CloseIcon /></button>
        </header>

        <nav className="drawer-tabs" role="tablist">
          {(['trace', 'answer', 'audit'] as Tab[]).map((t) => (
            <button key={t} type="button" role="tab" aria-selected={tab === t} className={tab === t ? 'on' : ''}
                    onClick={() => setTab(t)}>
              {t === 'trace' ? 'Trace' : t === 'answer' ? 'Answer & sources' : `Audit log${turn ? ` (${turn.audit.length})` : ''}`}
            </button>
          ))}
        </nav>

        <div className="drawer-body trace-body">
          {error && <div className="error-text">{error}</div>}
          {!turn && !error && <div className="muted">Loading…</div>}

          {turn && tab === 'trace' && (tr ? (
            <div className="trace-split">
              <SpanTree spans={tr.spans} selected={span} onSelect={setSpan} />
              <SpanDetail span={selected} />
            </div>
          ) : (
            <div className="notice">
              <p>{TRACE_NOTE[turn.trace_status]}</p>
              {turn.trace_error && <p className="small muted">{turn.trace_error}</p>}
              {turn.trace_status === 'pending' && <button type="button" className="btn" onClick={load}>Retry</button>}
            </div>
          ))}

          {turn && tab === 'answer' && (
            <div className="answer-pane">
              {turn.status === 'error' && turn.error && (
                <div className="notice notice-bad">Failed: {turn.error.type} {turn.error.message}</div>
              )}
              <div className="md"><Markdown text={turn.answer || '_(no answer)_'} /></div>
              {turn.sources.length > 0 && (
                <>
                  <h4>Sources</h4>
                  <table className="data-table">
                    <thead><tr><th>Id</th><th>Agent</th><th>Source</th><th>Cited</th><th className="num">Rows</th></tr></thead>
                    <tbody>
                      {turn.sources.map((s) => (
                        <tr key={s.id}>
                          <td><code>{s.id}</code></td><td>{agentName(s.agent)}</td>
                          <td>{s.title ?? s.sop_id}{s.sql && <details><summary className="small muted">SQL</summary><SqlBlock sql={s.sql} /></details>}</td>
                          <td>{s.cited ? 'yes' : <span className="muted">no</span>}</td>
                          <td className="num">{s.row_count ?? ''}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
              {turn.feedback_rating != null && (
                <p className="small">User feedback: {turn.feedback_rating === 1 ? '👍' : '👎'} {turn.feedback_comment}</p>
              )}
              {tr && tr.assessments.length > 0 && (
                <>
                  <h4>Assessments on the MLflow trace</h4>
                  <ul className="small">
                    {tr.assessments.map((a, i) => (
                      <li key={i}><code>{a.name}</code> = {String(a.value)} <span className="muted">by {a.source ?? 'unknown'}</span>
                        {a.rationale && <> · {a.rationale}</>}</li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          )}

          {turn && tab === 'audit' && (
            <div className="audit-pane">
              <p className="muted small">Recorded in Postgres for every turn (<code>app.tool_calls</code>): exact SQL and the store
                scope each data access was restricted to.</p>
              <table className="data-table">
                <thead><tr><th>Agent</th><th>Tool</th><th>Status</th><th className="num">Rows</th><th className="num">Time</th><th>Scope</th><th>Details</th></tr></thead>
                <tbody>
                  {turn.audit.map((c) => (
                    <tr key={c.tool_use_id} className={c.status !== 'success' ? 'is-error' : ''}>
                      <td><span className={`agent-tag a-${c.agent_name}`}>{agentName(c.agent_name)}</span></td>
                      <td><code>{c.tool_name}</code></td>
                      <td>{c.status === 'success' ? <span className="status status-ok">✓ ok</span>
                        : <span className="status status-bad">● {c.status}</span>}</td>
                      <td className="num">{c.row_count ?? ''}</td>
                      <td className="num">{fmtMs(c.duration_ms)}</td>
                      <td className="small">{c.data_scope.join(', ')}</td>
                      <td className="audit-detail">
                        <details><summary className="small">input</summary><pre className="json">{pretty(c.input)}</pre></details>
                        {c.sql_text && <details><summary className="small">SQL</summary><SqlBlock sql={c.sql_text} /></details>}
                        {c.error_message && <div className="error-text small">{c.error_message}</div>}
                        {c.tool_name === 'run_sql' && c.status === 'success' && c.sql_text && <FlagQuery call={c} />}
                        {c.tool_name === 'run_verified_query' && <div className="small"><VerifiedBadge status="approved" /> verified query</div>}
                      </td>
                    </tr>
                  ))}
                  {turn.audit.length === 0 && <tr><td colSpan={7} className="muted center">No tool calls (answered without agents).</td></tr>}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </aside>
    </div>
  )
}

/** Propose an agent-written query for the verified-query review queue (or show where it already is). */
function FlagQuery({ call }: { call: AuditCall }) {
  const [state, setState] = useState(call.verified_status)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  if (state) return <div className="small vq-flagged"><VerifiedBadge status={state} /> in verified queries</div>
  const flag = async () => {
    setBusy(true); setError(null)
    try { await adminApi.flagQuery(call.tool_call_id); setState('candidate') }
    catch (e) { setError(e instanceof ApiError ? e.message : 'Could not flag the query.') }
    finally { setBusy(false) }
  }
  return (
    <div className="small">
      <button type="button" className="link-btn" onClick={flag} disabled={busy}>⚑ Propose as verified query</button>
      {error && <div className="error-text">{error}</div>}
    </div>
  )
}
