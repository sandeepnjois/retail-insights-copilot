/*
 * Admin usage dashboard: totals, turns per day, per-user breakdown, and agent and tool health.
 */
import { useAgentNames } from '../../agents'
import { useEffect, useState } from 'react'
import { adminApi } from '../../api'
import type { AdminFilters, AnswerCacheStats, TurnOnly, UsageOverview } from '../../types'
import { DayChart } from './DayChart'
import { fmtCompact, fmtDateTime, fmtInt, fmtMs, fmtPct } from './format'
import { personaTone } from '../../usecase'

function Stat({ label, value, sub }: { label: string; value: string; sub?: React.ReactNode }) {
  return (
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  )
}

/** Usage dashboard: totals, turns per day, per-user breakdown, agent and tool health. */
export function UsageTab({ filters, onDrill }: {
  filters: AdminFilters
  onDrill: (patch: Partial<AdminFilters> & { only?: TurnOnly }) => void
}) {
  const agentName = useAgentNames()
  const [data, setData] = useState<UsageOverview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [cache, setCache] = useState<AnswerCacheStats | null>(null)
  const [flushed, setFlushed] = useState<string | null>(null)
  useEffect(() => { adminApi.answerCache().then(setCache).catch(() => setCache(null)) }, [])
  const flush = async () => {
    const r = await adminApi.flushAnswerCache()
    setFlushed(`${r.flushed} cached answer${r.flushed === 1 ? '' : 's'} flushed`)
    adminApi.answerCache().then(setCache).catch(() => {})
  }
  const { from, to, user, persona } = filters

  useEffect(() => {
    let live = true
    setError(null)
    adminApi.overview({ from, to, user, persona })
      .then((d) => live && setData(d))
      .catch((e) => live && setError(e.message))
    return () => { live = false }
  }, [from, to, user, persona])

  if (error) return <div className="admin-empty error-text">{error}</div>
  if (!data) return <div className="admin-empty muted">Loading…</div>
  const t = data.totals
  const rated = t.thumbs_up + t.thumbs_down

  return (
    <div className="usage">
      <section className="stats" aria-label="Totals">
        <Stat label="Chat turns" value={fmtInt(t.turns)}
              sub={`${fmtInt(t.conversations)} conversations · ${fmtInt(t.users)} users`} />
        <Stat label="Latency (avg)" value={fmtMs(t.avg_latency_ms)}
              sub={`p50 ${fmtMs(t.p50_latency_ms)} · p95 ${fmtMs(t.p95_latency_ms)}`} />
        <Stat label="Failed turns" value={fmtInt(t.errors)}
              sub={<button type="button" className="link-btn" onClick={() => onDrill({ only: 'tool_errors' })}>
                {fmtInt(t.turns_with_tool_errors)} with tool errors →</button>} />
        <Stat label="Feedback" value={rated ? fmtPct(t.thumbs_up, rated) : '–'}
              sub={<>positive · 👍 {t.thumbs_up} · <button type="button" className="link-btn"
                    onClick={() => onDrill({ only: 'negative' })}>👎 {t.thumbs_down}</button></>} />
        <Stat label="Tokens" value={fmtCompact(t.input_tokens + t.output_tokens)}
              sub={`${fmtCompact(t.input_tokens)} in · ${fmtCompact(t.output_tokens)} out`} />
        <Stat label="Traced" value={fmtPct(t.traced, t.turns)}
              sub={data.tracing.enabled
                ? (data.tracing.experiment_url
                    ? <a href={data.tracing.experiment_url} target="_blank" rel="noreferrer">{fmtInt(t.traced)} turns in MLflow ↗</a>
                    : `${fmtInt(t.traced)} turns`)
                : 'tracing is off'} />
        <Stat label="Answered from cache" value={fmtPct(t.cache_hits, t.turns)}
              sub={<>{fmtInt(t.cache_hits)} turns, no LLM calls
                {cache && <> · {cache.enabled ? `${fmtInt(cache.live)} cached answers` : 'cache off'}
                  {cache.enabled && cache.live > 0 && <> · <button type="button" className="link-btn" onClick={flush}>flush</button></>}</>}
                {flushed && <div>{flushed}</div>}</>} />
      </section>

      <section className="card">
        <header className="card-head"><h3>Chat turns per day</h3>
          <span className="muted small">{t.first_at ? `${fmtDateTime(t.first_at)} – ${fmtDateTime(t.last_at)}` : ''}</span></header>
        <DayChart rows={data.by_day} />
      </section>

      <section className="card">
        <header className="card-head"><h3>By user</h3><span className="muted small">Select a row to see that user's turns</span></header>
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr>
              <th>User</th><th>Persona</th><th className="num">Turns</th><th className="num">Conversations</th>
              <th className="num">Failed</th><th className="num">Tool errors</th><th className="num">Avg latency</th>
              <th className="num">👍</th><th className="num">👎</th><th className="num">Tokens</th><th>Last active</th>
            </tr></thead>
            <tbody>
              {data.by_user.map((u) => (
                <tr key={u.username} className="clickable" tabIndex={0}
                    onClick={() => onDrill({ user: u.username, only: '' })}
                    onKeyDown={(e) => e.key === 'Enter' && onDrill({ user: u.username, only: '' })}>
                  <td><strong>{u.display_name}</strong> <span className="muted small">{u.username}</span></td>
                  <td><span className={`persona-chip ${personaTone(u.persona_code)}`}>{u.persona_name}</span></td>
                  <td className="num">{fmtInt(u.turns)}</td><td className="num">{fmtInt(u.conversations)}</td>
                  <td className="num">{fmtInt(u.errors)}</td><td className="num">{fmtInt(u.turns_with_tool_errors)}</td>
                  <td className="num">{fmtMs(u.avg_latency_ms)}</td>
                  <td className="num">{u.thumbs_up || ''}</td><td className="num">{u.thumbs_down || ''}</td>
                  <td className="num">{fmtCompact(u.tokens)}</td><td>{fmtDateTime(u.last_at)}</td>
                </tr>
              ))}
              {data.by_user.length === 0 && <tr><td colSpan={11} className="muted center">No turns in this range.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card">
        <header className="card-head"><h3>Agents &amp; tools</h3>
          <span className="muted small">From the tool-call audit: delegations by the Copilot, tool calls by each agent</span></header>
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr>
              <th>Agent</th><th>Tool</th><th className="num">Calls</th><th className="num">Errors</th>
              <th className="num">Error rate</th><th className="num">Avg</th><th className="num">p95</th><th className="num">Avg rows</th>
            </tr></thead>
            <tbody>
              {data.by_tool.map((r, i) => (
                <tr key={`${r.agent_name}-${r.tool_name}`}
                    className={i > 0 && data.by_tool[i - 1].agent_name !== r.agent_name ? 'group-start' : ''}>
                  <td>{i === 0 || data.by_tool[i - 1].agent_name !== r.agent_name
                    ? <span className={`agent-tag a-${r.agent_name}`}>{agentName(r.agent_name)}</span> : ''}</td>
                  <td><code>{r.tool_name}</code></td>
                  <td className="num">{fmtInt(r.calls)}</td><td className="num">{fmtInt(r.errors)}</td>
                  <td className="num">{r.errors ? fmtPct(r.errors, r.calls) : '–'}</td>
                  <td className="num">{fmtMs(r.avg_ms)}</td><td className="num">{fmtMs(r.p95_ms)}</td>
                  <td className="num">{r.avg_rows == null ? '–' : fmtInt(r.avg_rows)}</td>
                </tr>
              ))}
              {data.by_tool.length === 0 && <tr><td colSpan={8} className="muted center">No tool calls in this range.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
