/*
 * Admin: every chat turn, newest first; selecting one opens its trace.
 */
import { useAgentNames } from '../../agents'
import { useEffect, useState } from 'react'
import { adminApi } from '../../api'
import type { AdminFilters, TurnRow } from '../../types'
import { fmtDateTime, fmtInt, fmtMs } from './format'
import { TurnDrawer } from './TurnDrawer'
import { personaTone } from '../../usecase'

function StatusCell({ t }: { t: TurnRow }) {
  if (t.status === 'error') return <span className="status status-bad">● failed</span>
  if (t.status === 'cancelled') return <span className="status status-warn" title="The user pressed Stop">■ stopped</span>
  if (t.status !== 'complete') return <span className="status">{t.status}</span>
  if (t.tool_errors > 0) return <span className="status status-warn">▲ {t.tool_errors} tool error{t.tool_errors > 1 ? 's' : ''}</span>
  return <span className="status status-ok">✓ ok</span>
}

/** Every chat turn, newest first. Select one to open its trace. */
export function TracesTab({ filters, selected, onSelect }: {
  filters: AdminFilters; selected: string | null; onSelect: (messageId: string | null) => void
}) {
  const agentName = useAgentNames()
  const [items, setItems] = useState<TurnRow[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const { from, to, user, persona, only } = filters

  useEffect(() => {
    let live = true
    setLoading(true); setError(null)
    adminApi.turns({ from, to, user, persona, only })
      .then((p) => { if (live) { setItems(p.items); setCursor(p.next_cursor) } })
      .catch((e) => live && setError(e.message))
      .finally(() => live && setLoading(false))
    return () => { live = false }
  }, [from, to, user, persona, only])

  const more = async () => {
    setLoading(true)
    try {
      const p = await adminApi.turns({ from, to, user, persona, only }, cursor)
      setItems((l) => [...l, ...p.items]); setCursor(p.next_cursor)
    } catch (e) { setError((e as Error).message) } finally { setLoading(false) }
  }

  return (
    <div className="traces">
      {error && <div className="admin-empty error-text">{error}</div>}
      <section className="card flush">
        <div className="table-scroll">
          <table className="data-table turns-table">
            <thead><tr>
              <th>Asked</th><th>User</th><th>Question</th><th>Agents</th><th className="num">Latency</th>
              <th className="num">Tokens</th><th className="num">Tool calls</th><th>Feedback</th><th>Status</th><th>Trace</th>
            </tr></thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.message_id} tabIndex={0} aria-selected={selected === t.message_id}
                    className={`clickable ${selected === t.message_id ? 'is-selected' : ''}`}
                    onClick={() => onSelect(t.message_id)} onKeyDown={(e) => e.key === 'Enter' && onSelect(t.message_id)}>
                  <td className="nowrap">{fmtDateTime(t.asked_at)}</td>
                  <td className="nowrap"><div>{t.display_name}</div>
                    <span className={`persona-chip ${personaTone(t.persona_code)}`}>{t.persona_name}</span></td>
                  <td className="question-cell"><div className="clamp">{t.question}</div>
                    {t.conversation_title && <div className="muted small clamp1">in “{t.conversation_title}”</div>}</td>
                  <td>{t.stop_reason === 'cache' ? <span className="agent-tag a-cache" title="Reused from the answer cache: no LLM calls">⚡ answer cache</span>
                    : t.agents.length ? t.agents.map((a) => (
                    <span key={a} className={`agent-tag a-${a}`}>{agentName(a)}</span>)) : <span className="muted small">none</span>}</td>
                  <td className="num">{fmtMs(t.latency_ms)}</td>
                  <td className="num">{t.input_tokens != null ? fmtInt((t.input_tokens ?? 0) + (t.output_tokens ?? 0)) : '–'}</td>
                  <td className="num">{t.tool_calls}</td>
                  <td>{t.feedback_rating === 1 ? '👍' : t.feedback_rating === -1 ? '👎' : ''}</td>
                  <td className="nowrap"><StatusCell t={t} /></td>
                  <td>{t.trace_id ? <span className="trace-yes">MLflow</span> : <span className="muted small">audit only</span>}</td>
                </tr>
              ))}
              {!loading && items.length === 0 && (
                <tr><td colSpan={10} className="muted center">No chat turns match these filters.</td></tr>
              )}
            </tbody>
          </table>
        </div>
        <div className="table-foot">
          {loading ? <span className="muted small">Loading…</span>
            : cursor ? <button type="button" className="btn" onClick={more}>Load more</button>
            : items.length > 0 && <span className="muted small">{items.length} turns</span>}
        </div>
      </section>
      {selected && <TurnDrawer messageId={selected} onClose={() => onSelect(null)} />}
    </div>
  )
}
