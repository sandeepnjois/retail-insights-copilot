import { useCallback, useEffect, useState } from 'react'
import { adminApi, ApiError } from '../../api'
import { relTime, STATUS_LABEL, statusClass } from '../../alerts'
import type { AdminAlertDetail, AdminAlerts } from '../../types'
import { CloseIcon } from '../Icons'
import { fmtDateTime, fmtInt } from './format'
import { useEscape } from './hooks'
import { Toggle } from './ModelsTab'
import { w } from '../../usecase'

/*
 * Alerts: every alert people have set (in chat or the form), whose it is, what it watches, when it last ran and what it
 * found, and how its notifications were delivered. Admins can pause, resume, delete or check any alert (a check runs
 * under the owner's data access), and run the scheduler's job now. The scheduler's heartbeat and the delivery channels
 * set up on this deployment are shown on top.
 */

const msg = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback)
const AUDIT_LABEL: Record<string, string> = {
  created: 'Created', edited: 'Edited', paused: 'Paused', resumed: 'Resumed', deleted: 'Deleted', checked: 'Checked now',
}

export function AlertsTab() {
  const [data, setData] = useState<AdminAlerts | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [loadedAt, setLoadedAt] = useState(0)          // when the heartbeat was read (is the scheduler alive?)
  const load = useCallback(() => adminApi.alerts().then((d) => { setData(d); setLoadedAt(Date.now()) })
    .catch((e) => setError(msg(e, 'Could not load the alerts.'))), [])
  useEffect(() => { load() }, [load])

  const act = async (id: string, fn: () => Promise<unknown>) => {
    setBusy(id); setError(null)
    try { await fn() } catch (e) { setError(msg(e, 'That did not work.')) } finally { setBusy(null); load() }
  }
  const runNow = () => act('run', async () => {
    const r = await adminApi.runAlerts()
    setNote(`Checked ${r.checked ?? 0} due alert${r.checked === 1 ? '' : 's'}; ${r.fired ?? 0} fired, ${r.sent ?? 0} notification${r.sent === 1 ? '' : 's'} sent${r.errors ? `, ${r.errors} error${r.errors === 1 ? '' : 's'}` : ''}.`)
  })
  const alerts = data?.alerts ?? []
  const hb = data?.scheduler.heartbeat
  const alive = !!hb?.last && loadedAt / 1000 - hb.last.at < (data?.scheduler.tick_seconds ?? 60) * 3
  const sent = Object.values(data?.stats.deliveries ?? {}).reduce((n, d) => n + (d.sent ?? 0), 0)
  const failed = Object.values(data?.stats.deliveries ?? {}).reduce((n, d) => n + (d.failed ?? 0), 0)
  return (
    <div className="usage">
      <div className="stats">
        <div className="stat"><div className="stat-label">Alerts</div><div className="stat-value">{fmtInt(alerts.length)}</div>
          <div className="stat-sub">{alerts.filter((a) => a.enabled).length} on · {new Set(alerts.map((a) => a.account_username)).size} people</div></div>
        <div className="stat"><div className="stat-label">Fired (7 days)</div><div className="stat-value">{fmtInt(data?.stats.events)}</div>
          <div className="stat-sub">{alerts.filter((a) => a.last_status === 'error').length
            ? <span className="status-bad">{alerts.filter((a) => a.last_status === 'error').length} can't be checked</span> : 'all checks working'}</div></div>
        <div className="stat"><div className="stat-label">Delivered (7 days)</div><div className="stat-value">{fmtInt(sent)}</div>
          <div className="stat-sub">{failed ? <span className="status-bad">{failed} failed</span> : 'none failed'} · email and chat</div></div>
        <div className="stat"><div className="stat-label">Scheduler</div>
          <div className="stat-value">{!data?.scheduler.enabled ? <span className="status-warn">off</span> : alive ? <span className="status-ok">running</span> : <span className="status-bad">not running</span>}</div>
          <div className="stat-sub">{hb?.last ? `last tick ${relTime(new Date(hb.last.at * 1000).toISOString())}` : 'no heartbeat yet'} · every {data?.scheduler.tick_seconds ?? 60}s</div></div>
      </div>
      <section className="card flush">
        <header className="card-head vq-head">
          <span className="muted small">People set alerts in their own words; each becomes a governed rule on a KPI, checked on its
            schedule under the owner's data access. Email: {data?.channels.email.available ? <strong>{data.channels.email.from}</strong>
              : <span className="status-warn">not set up (SMTP_HOST, SMTP_FROM)</span>} · Chat webhooks: {data?.channels.chat.hosts.join(', ') || 'none allowed'}.</span>
          <button type="button" className="btn" disabled={busy === 'run'} onClick={runNow}>{busy === 'run' ? 'Running…' : 'Run due checks now'}</button>
        </header>
        {note && <div className="admin-empty small">{note}</div>}
        {error && <div className="admin-empty error-text">{error}</div>}
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr><th>Alert</th><th>Owner</th><th>Checked</th><th>Last result</th><th className="num">Fired</th><th>Next</th><th>On</th></tr></thead>
            <tbody>
              {alerts.map((a) => (
                <tr key={a.rule_id} tabIndex={0} className={`clickable ${a.enabled ? '' : 'is-off'}`} onClick={() => setOpen(a.rule_id)}
                    onKeyDown={(e) => e.key === 'Enter' && setOpen(a.rule_id)}>
                  <td className="question-cell">
                    <div className="clamp"><strong>{a.name}</strong> <span className="muted small">{a.kpi_code} · v{a.version}</span>
                      <span className="origin-badge">{a.origin === 'chat' ? 'from chat' : a.origin}</span></div>
                    <div className="muted small clamp">{a.description}</div>
                  </td>
                  <td className="small">{a.display_name}<div className="muted">{a.account_username !== a.username ? a.account_username : a.username} · {a.persona_code.replace(/_/g, ' ')}</div></td>
                  <td className="small nowrap">{a.cadence}</td>
                  <td className={`small ${statusClass(a.last_status)}`}>
                    <span className="alert-pill">{STATUS_LABEL[a.last_status]}</span>
                    {a.last_status === 'error' && <div className="status-bad clamp">{a.last_error}</div>}
                    {a.last_run_at && <div className="muted">{fmtDateTime(a.last_run_at)}</div>}
                  </td>
                  <td className="num">{fmtInt(a.fired_count)}{a.failed_deliveries ? <div className="status-bad small">{a.failed_deliveries} not delivered</div> : null}</td>
                  <td className="small nowrap">{a.enabled ? fmtDateTime(a.next_run_at) : <span className="muted">paused</span>}</td>
                  <td><Toggle on={a.enabled} disabled={busy === a.rule_id} label={`${a.enabled ? 'Pause' : 'Resume'} ${a.name}`}
                              onChange={(v) => act(a.rule_id, () => adminApi.setAlertEnabled(a.rule_id, v))} /></td>
                </tr>
              ))}
              {data && !alerts.length && <tr><td colSpan={7} className="muted center">No alerts yet. People set them in chat (“tell me when …”) or under the bell.</td></tr>}
            </tbody>
          </table>
        </div>
        {!data && !error && <div className="table-foot"><span className="muted small">Loading…</span></div>}
      </section>
      {open && <AlertDrawer ruleId={open} onClose={() => setOpen(null)} onChanged={load} />}
    </div>
  )
}

function AlertDrawer({ ruleId, onClose, onChanged }: { ruleId: string; onClose: () => void; onChanged: () => void }) {
  const [a, setA] = useState<AdminAlertDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [confirm, setConfirm] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  useEscape(onClose)
  const reload = useCallback(() => adminApi.alert(ruleId).then(setA).catch((e) => setError(msg(e, 'Could not load the alert.'))), [ruleId])
  useEffect(() => { reload() }, [reload])
  const run = async (label: string, fn: () => Promise<string | void>) => {
    setBusy(label); setError(null); setNote(null)
    try { const n = await fn(); if (n) setNote(n); onChanged(); reload() } catch (e) { setError(msg(e, 'That did not work.')) } finally { setBusy(null) }
  }
  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="drawer vq-drawer" role="dialog" aria-modal="true" aria-labelledby="alert-title" onMouseDown={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div>
            <h2 id="alert-title">{a?.name ?? 'Alert'}</h2>
            {a && <div className="muted small">{a.owner.display_name} ({a.owner.username}) · {a.persona_code.replace(/_/g, ' ')} · {a.owner.timezone}</div>}
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><CloseIcon /></button>
        </header>
        <div className="drawer-body vq-body">
          {error && <div className="error-text small">{error}</div>}
          {note && <div className="muted small">{note}</div>}
          {!a ? <div className="muted small">Loading…</div> : <>
            <p className="alert-card-rule">{a.description}</p>
            <dl className="kv small">
              <dt>KPI</dt><dd>{a.kpi.kpi_name} ({a.kpi.kpi_code})</dd>
              <dt>{w('units', true)}</dt><dd>{a.scope.length ? a.scope.map((s) => s.name !== s.id ? `${s.id} ${s.name}` : s.id).join(', ') : `all the owner's ${w('units')}`}</dd>
              <dt>Asked as</dt><dd>{a.request_text ? `“${a.request_text}”` : <span className="muted">set with the form</span>}</dd>
              <dt>Last check</dt><dd className={statusClass(a.last_status)}>{STATUS_LABEL[a.last_status]}{a.last_run_at ? ` · ${fmtDateTime(a.last_run_at)}` : ''}
                {(a.last_result as { message?: string })?.message ? ` · ${(a.last_result as { message?: string }).message}` : ''}</dd>
              <dt>Next check</dt><dd>{a.enabled ? fmtDateTime(a.next_run_at) : 'paused'}</dd>
            </dl>
            <div className="lib-actions">
              <button type="button" disabled={!!busy} onClick={() => run('check', async () => {
                const r = await adminApi.checkAlert(a.rule_id); return `Checked as the owner: ${r.message}`
              })}>{busy === 'check' ? 'Checking…' : 'Check now'}</button>
              <button type="button" disabled={!!busy} onClick={() => run('toggle', async () => { await adminApi.setAlertEnabled(a.rule_id, !a.enabled) })}>
                {a.enabled ? 'Pause' : 'Resume'}</button>
              {confirm
                ? <span className="lib-confirm">Delete it for its owner?
                    <button type="button" className="danger" onClick={() => run('delete', async () => { await adminApi.deleteAlert(a.rule_id); onClose() })}>Delete</button>
                    <button type="button" onClick={() => setConfirm(false)}>Cancel</button></span>
                : <button type="button" className="danger" onClick={() => setConfirm(true)}>Delete</button>}
            </div>
            <h3 className="drawer-h3">Notifications ({a.events.length})</h3>
            {!a.events.length && <div className="muted small">It hasn't fired yet.</div>}
            <ul className="alert-events is-admin">
              {a.events.map((ev) => (
                <li key={ev.event_id} className="alert-event">
                  <div className="alert-event-head"><strong>{ev.title}</strong><span className="muted small">{fmtDateTime(ev.fired_at)}</span></div>
                  <p className="alert-event-msg">{ev.message}</p>
                  {ev.diagnosis?.headline && <div className="alert-why"><span className="alert-why-label">Why</span> {ev.diagnosis.headline}</div>}
                  <div className="muted small">
                    {ev.deliveries.length ? ev.deliveries.map((d, i) => (
                      <span key={i} className={d.status === 'failed' ? 'status-bad' : d.status === 'sent' ? '' : 'status-warn'}>
                        {i ? ' · ' : ''}{d.channel} {d.status}{d.target ? ` to ${d.target}` : ''}{d.attempts > 1 ? ` (${d.attempts} tries)` : ''}{d.error ? `: ${d.error}` : ''}
                      </span>)) : 'in the app only'}
                    {ev.read_at ? ' · read' : ' · unread'}{ev.conversation_id ? ' · explained in chat' : ''}
                  </div>
                </li>
              ))}
            </ul>
            <h3 className="drawer-h3">Change log</h3>
            <ul className="audit-log small">
              {a.audit.map((x, i) => (
                <li key={i}><span className="muted">{fmtDateTime(x.created_at)}</span> {AUDIT_LABEL[x.action] ?? x.action}
                  {x.actor ? <> by <strong>{x.actor}</strong></> : null}
                  {x.action === 'checked' && x.detail.status ? <span className="muted"> · {String(x.detail.status)}</span> : null}</li>
              ))}
            </ul>
          </>}
        </div>
      </aside>
    </div>
  )
}
