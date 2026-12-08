import { useCallback, useEffect, useMemo, useState } from 'react'
import { alertsApi, ApiError } from '../api'
import { alertsChanged, fmtKpi, relTime, STATUS_LABEL, statusClass, unitHint, whenText, type OpenAlerts } from '../alerts'
import type { AlertChannel, AlertCondition, AlertEvent, AlertFields, AlertOptions, AlertRule } from '../types'
import { BellIcon, CloseIcon, PlusIcon, TrashIcon } from './Icons'

/*
 * Alerts (the bell in the sidebar). Two tabs:
 *   Notifications   alerts that fired, newest first: what happened, why (the driver-tree diagnosis headline), where it
 *                   was delivered, and "Why did this happen?" which opens a chat asking the copilot (linked, so the
 *                   next click reopens it)
 *   Your alerts     the rules: in words, last and next check, pause / resume, check now, edit, delete, and a form for
 *                   a new one (most people set them in chat: "tell me when ...")
 */

const msg = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback)
const CONDITIONS: { value: AlertCondition; label: string }[] = [
  { value: 'above', label: 'Goes above' }, { value: 'below', label: 'Goes below' }, { value: 'status', label: 'Has status' },
  { value: 'rises', label: 'Rises by' }, { value: 'falls', label: 'Falls by' },
]
const CHANNEL_LABEL: Record<AlertChannel, string> = { in_app: 'In the app', email: 'Email', chat: 'Chat channel' }
const DELIVERY_LABEL: Record<string, string> = { sent: 'sent', failed: 'failed', held: 'held (quiet hours)', pending: 'sending', skipped: 'not sent' }

export function AlertsPanel({ onClose, onExplain, focus, onUnread }: {
  onClose: () => void
  onExplain: (event: AlertEvent) => void            // open (or start) the chat that explains a notification
  focus: OpenAlerts                                  // which tab, rule or notification to show first
  onUnread: (n: number) => void
}) {
  const [tab, setTab] = useState<'notifications' | 'rules'>(focus.tab ?? 'notifications')
  const [events, setEvents] = useState<AlertEvent[] | null>(null)
  const [rules, setRules] = useState<AlertRule[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [editing, setEditing] = useState<AlertRule | 'new' | null>(null)
  const [options, setOptions] = useState<AlertOptions | null>(null)

  const loadEvents = useCallback(() => alertsApi.events({ limit: 100 }).then(setEvents)
    .catch((e) => { setEvents([]); setError(msg(e, 'Could not load your notifications.')) }), [])
  const loadRules = useCallback(() => alertsApi.list().then((r) => { setRules(r.alerts); onUnread(r.unread) })
    .catch((e) => { setRules([]); setError(msg(e, 'Could not load your alerts.')) }), [onUnread])
  useEffect(() => { loadEvents(); loadRules() }, [loadEvents, loadRules])
  useEffect(() => { alertsApi.options().then(setOptions).catch(() => {}) }, [])
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === 'Escape' && (editing ? setEditing(null) : onClose())
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onClose, editing])
  useEffect(() => {                                 // a notification link (#/alerts/<id>) shows that one as read
    if (focus.eventId) alertsApi.markRead([focus.eventId]).then((r) => onUnread(r.unread)).catch(() => {})
  }, [focus.eventId, onUnread])

  const unread = (events ?? []).filter((e) => !e.read_at).length
  const markAll = async () => {
    const r = await alertsApi.markRead(null).catch(() => null)
    if (r) { onUnread(r.unread); setEvents((l) => l?.map((e) => ({ ...e, read_at: e.read_at ?? new Date().toISOString() })) ?? null) }
    alertsChanged()
  }
  const changed = () => { loadRules(); alertsChanged() }

  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="drawer alerts-drawer" role="dialog" aria-modal="true" aria-labelledby="alerts-title" onMouseDown={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div>
            <h2 id="alerts-title">Alerts</h2>
            <div className="muted small">
              {rules ? `${rules.filter((r) => r.enabled).length} on · ${rules.length} alert${rules.length === 1 ? '' : 's'}` : 'Loading…'}
              {' · '}checked against your governed KPIs, only for data you can see
            </div>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><CloseIcon /></button>
        </header>
        <div className="lib-tabs" role="tablist">
          <button type="button" role="tab" aria-selected={tab === 'notifications'} className={tab === 'notifications' ? 'on' : ''}
                  onClick={() => setTab('notifications')}>Notifications{unread ? ` (${unread})` : ''}</button>
          <button type="button" role="tab" aria-selected={tab === 'rules'} className={tab === 'rules' ? 'on' : ''}
                  onClick={() => setTab('rules')}>Your alerts{rules?.length ? ` (${rules.length})` : ''}</button>
          {tab === 'notifications' && unread > 0 && <button type="button" className="link-btn alerts-markall" onClick={markAll}>Mark all read</button>}
          {tab === 'rules' && !editing && (
            <button type="button" className="link-btn alerts-markall" onClick={() => setEditing('new')}><PlusIcon size={13} /> New alert</button>
          )}
        </div>
        <div className="drawer-body">
          {error && <div className="error-text small pad">{error}</div>}
          {tab === 'notifications' && (
            <Notifications events={events} focusId={focus.eventId} onExplain={onExplain}
                           onRead={(ids) => alertsApi.markRead(ids).then((r) => { onUnread(r.unread); alertsChanged() }).catch(() => {})}
                           onDismiss={async (ev) => {
                             setEvents((l) => l?.filter((x) => x.event_id !== ev.event_id) ?? null)
                             await alertsApi.dismiss(ev.event_id).catch(() => loadEvents())
                             alertsChanged()
                           }}
                           onReadLocal={(id) => setEvents((l) => l?.map((e) => (e.event_id === id ? { ...e, read_at: new Date().toISOString() } : e)) ?? null)}
                           onRules={() => setTab('rules')} />
          )}
          {tab === 'rules' && (editing && !options ? <div className="muted small pad">Loading…</div> : editing
            ? <AlertForm rule={editing === 'new' ? null : editing} options={options}
                         onCancel={() => setEditing(null)} onSaved={() => { setEditing(null); changed(); loadEvents() }} />
            : <Rules rules={rules} focusId={focus.ruleId} onEdit={setEditing} onChanged={() => { changed(); loadEvents() }} />)}
        </div>
      </aside>
    </div>
  )
}

// -- notifications ----------------------------------------------------------------------------------------------
function Notifications({ events, focusId, onExplain, onRead, onReadLocal, onDismiss, onRules }: {
  events: AlertEvent[] | null; focusId?: string
  onExplain: (e: AlertEvent) => void; onRead: (ids: string[]) => void; onReadLocal: (id: string) => void
  onDismiss: (e: AlertEvent) => void; onRules: () => void
}) {
  if (events === null) return <div className="muted small pad">Loading…</div>
  if (!events.length) {
    return (
      <div className="library-empty">
        <p><strong>No notifications yet.</strong></p>
        <p className="muted small">When one of your alerts is met, it shows up here (and by email or in your chat channel if
          you chose those). Set one in chat, e.g. “tell me when a KPI goes above a level”, or <button type="button"
          className="link-btn" onClick={onRules}>add one here</button>.</p>
      </div>
    )
  }
  return (
    <ul className="alert-events">
      {events.map((ev) => (
        <li key={ev.event_id} className={`alert-event ${ev.read_at ? '' : 'is-unread'} ${focusId === ev.event_id ? 'is-focus' : ''}`}
            onMouseEnter={() => { if (!ev.read_at) { onReadLocal(ev.event_id); onRead([ev.event_id]) } }}>
          <div className="alert-event-head">
            <span className="alert-event-dot" aria-hidden />
            <strong>{ev.title}</strong>
            <span className="muted small" title={whenText(ev.fired_at)}>{relTime(ev.fired_at)}</span>
          </div>
          <p className="alert-event-msg">{ev.message}</p>
          {ev.breaches.length > 1 && (
            <ul className="alert-event-lines">{ev.breaches.slice(0, 6).map((b) => <li key={b.scope_id}>{b.text}</li>)}</ul>
          )}
          {ev.diagnosis?.headline && (
            <div className="alert-why"><span className="alert-why-label">Why</span> {ev.diagnosis.headline}
              {ev.diagnosis.root_causes?.length > 0 && (
                <span className="muted small"> · root cause{ev.diagnosis.root_causes.length > 1 ? 's' : ''}: {ev.diagnosis.root_causes.map((c) => c.label).join(', ')}</span>
              )}
            </div>
          )}
          <div className="alert-event-foot">
            <button type="button" className="btn primary small-btn" onClick={() => onExplain(ev)}>
              {ev.conversation_id ? 'Open the explanation' : 'Why did this happen?'}</button>
            <button type="button" className="link-btn" onClick={() => onDismiss(ev)}>Dismiss</button>
            {!!ev.deliveries?.length && (
              <span className="muted small alert-deliveries">
                {ev.deliveries.map((d) => `${d.channel === 'chat' ? 'chat' : d.channel} ${DELIVERY_LABEL[d.status] ?? d.status}`).join(' · ')}
              </span>
            )}
          </div>
        </li>
      ))}
    </ul>
  )
}

// -- rules ------------------------------------------------------------------------------------------------------
function Rules({ rules, focusId, onEdit, onChanged }: {
  rules: AlertRule[] | null; focusId?: string; onEdit: (r: AlertRule) => void; onChanged: () => void
}) {
  const [busy, setBusy] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [results, setResults] = useState<Record<string, string>>({})
  if (rules === null) return <div className="muted small pad">Loading…</div>
  if (!rules.length) {
    return (
      <div className="library-empty">
        <BellIcon size={22} />
        <p><strong>No alerts yet.</strong></p>
        <p className="muted small">Ask in chat, in your own words: “tell me when … goes above …”, “every week, let me know if
          any … is RED on …”, “alert me if … drops 10%”. Or use “New alert” above.</p>
      </div>
    )
  }
  const run = async (id: string, fn: () => Promise<void>) => {
    setBusy(id); setError(null)
    try { await fn(); onChanged() } catch (e) { setError(msg(e, 'That did not work.')) } finally { setBusy(null) }
  }
  return (
    <>
      {error && <div className="error-text small pad">{error}</div>}
      <ul className="alert-rules">
        {rules.map((r) => {
          const last = r.last_result as Partial<{ message: string }>
          return (
            <li key={r.rule_id} className={`lib-item alert-rule ${r.enabled ? '' : 'is-paused'} ${focusId === r.rule_id ? 'is-focus' : ''}`}>
              <div className="alert-rule-head">
                <div className="alert-rule-text">
                  <div className="lib-name">{r.name}</div>
                  <div className="alert-rule-desc">{r.description}</div>
                </div>
                <button type="button" role="switch" aria-checked={r.enabled} aria-label={r.enabled ? `Pause ${r.name}` : `Resume ${r.name}`}
                        className={`switch ${r.enabled ? 'on' : ''}`} disabled={busy === r.rule_id}
                        onClick={() => run(r.rule_id, async () => { await alertsApi.edit(r.rule_id, { enabled: !r.enabled }) })}>
                  <span className="switch-knob" />
                </button>
              </div>
              <div className={`alert-rule-status ${statusClass(r.last_status)}`}>
                <span className="alert-pill">{r.enabled ? STATUS_LABEL[r.last_status] : 'Paused'}</span>
                <span className="small">
                  {results[r.rule_id] ?? (r.last_status === 'error' ? r.last_error : last?.message) ?? ''}
                  {r.last_run_at && <span className="muted"> · checked {relTime(r.last_run_at)}</span>}
                  {r.enabled && <span className="muted"> · next check {relTime(r.next_run_at)}</span>}
                  {r.fired_count > 0 && <span className="muted"> · fired {r.fired_count}×</span>}
                </span>
              </div>
              {r.request_text && <div className="muted small alert-rule-asked">You asked: “{r.request_text}”</div>}
              <div className="lib-actions">
                <button type="button" disabled={busy === r.rule_id} onClick={() => run(r.rule_id, async () => {
                  const out = await alertsApi.check(r.rule_id)
                  setResults((m) => ({ ...m, [r.rule_id]: out.check.message }))
                })}>{busy === r.rule_id ? 'Checking…' : 'Check now'}</button>
                <button type="button" onClick={() => onEdit(r)}>Edit</button>
                {confirm === r.rule_id
                  ? <span className="lib-confirm">Delete this alert?
                      <button type="button" className="danger" onClick={() => run(r.rule_id, async () => { await alertsApi.remove(r.rule_id); setConfirm(null) })}>Delete</button>
                      <button type="button" onClick={() => setConfirm(null)}>Cancel</button></span>
                  : <button type="button" className="danger" onClick={() => setConfirm(r.rule_id)}><TrashIcon size={13} /> Delete</button>}
              </div>
            </li>
          )
        })}
      </ul>
    </>
  )
}

// -- the form ---------------------------------------------------------------------------------------------------
function blank(o: AlertOptions | null): AlertFields {
  return { kpi_code: o?.kpis[0]?.kpi_code ?? '', condition: 'above', threshold: null, change_basis: 'percent', statuses: ['RED'],
           scope_ids: [], combine: 'each', window_periods: 1, cadence: 'weekly', channels: o?.default_channels ?? ['in_app'], name: '' }
}

function AlertForm({ rule, options, onCancel, onSaved }: {
  rule: AlertRule | null; options: AlertOptions | null; onCancel: () => void; onSaved: () => void
}) {
  const [f, setF] = useState<AlertFields>(() => rule ? {
    kpi_code: rule.kpi.kpi_code, condition: rule.condition, threshold: rule.threshold, change_basis: rule.change_basis,
    statuses: rule.statuses.length ? rule.statuses : ['RED'], scope_ids: rule.scope_ids, combine: rule.combine,
    window_periods: rule.window_periods, cadence: rule.cadence, channels: rule.channels, name: rule.name,
  } : blank(options))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const set = (p: Partial<AlertFields>) => setF((x) => ({ ...x, ...p }))
  const kpi = options?.kpis.find((k) => k.kpi_code === f.kpi_code)
  const words = options?.words ?? { unit: 'item', units: 'items', group: 'group', period: 'period', periods: 'periods' }
  const units = options?.scope_items ?? []
  const mine = useMemo(() => options?.kpis.filter((k) => k.mine) ?? [], [options])
  const others = useMemo(() => options?.kpis.filter((k) => !k.mine) ?? [], [options])
  const change = f.condition === 'rises' || f.condition === 'falls'

  const save = async () => {
    setSaving(true); setError(null)
    const body: AlertFields = { ...f, threshold: f.condition === 'status' ? null : f.threshold,
                                statuses: f.condition === 'status' ? f.statuses : [] }
    try {
      if (rule) await alertsApi.edit(rule.rule_id, body)
      else await alertsApi.create(body)
      onSaved()
    } catch (e) { setError(msg(e, 'Could not save the alert.')) } finally { setSaving(false) }
  }
  const toggle = <T extends string>(list: T[], v: T) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v])

  return (
    <form className="alert-form" onSubmit={(e) => { e.preventDefault(); save() }}>
      <h3>{rule ? 'Edit alert' : 'New alert'}</h3>
      <label className="af-row"><span>KPI</span>
        <select value={f.kpi_code} onChange={(e) => set({ kpi_code: e.target.value })} required>
          {mine.length > 0 && <optgroup label="Your KPIs">{mine.map((k) => <option key={k.kpi_code} value={k.kpi_code}>{k.kpi_name} ({k.kpi_code})</option>)}</optgroup>}
          {others.length > 0 && <optgroup label="Other KPIs">{others.map((k) => <option key={k.kpi_code} value={k.kpi_code}>{k.kpi_name} ({k.kpi_code})</option>)}</optgroup>}
        </select>
      </label>
      {kpi && <div className="muted small af-help">{kpi.direction === 'lower_is_better' ? 'Lower is better.' : 'Higher is better.'} {kpi.description}</div>}
      <div className="af-row"><span>When it</span>
        <div className="af-inline">
          <select value={f.condition} onChange={(e) => set({ condition: e.target.value as AlertCondition })} aria-label="Condition">
            {CONDITIONS.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
          </select>
          {f.condition === 'status'
            ? ['RED', 'AMBER'].map((s) => (
                <label key={s} className="af-check"><input type="checkbox" checked={f.statuses.includes(s)}
                  onChange={() => set({ statuses: toggle(f.statuses, s) })} /> {s}</label>))
            : <>
                <input type="number" step="any" value={f.threshold ?? ''} required aria-label="Threshold" className="af-num"
                       onChange={(e) => set({ threshold: e.target.value === '' ? null : Number(e.target.value) })} />
                {change
                  ? <select value={f.change_basis} onChange={(e) => set({ change_basis: e.target.value as 'percent' | 'absolute' })} aria-label="Change in">
                      <option value="percent">%</option>
                      <option value="absolute">{kpi?.unit === 'percent' ? 'points' : `in the KPI's unit${unitHint(kpi?.unit ?? '') ? ` (${unitHint(kpi?.unit ?? '')})` : ''}`}</option>
                    </select>
                  : <span className="muted small">{unitHint(kpi?.unit ?? '')}</span>}
              </>}
        </div>
      </div>
      {f.condition !== 'status' && !change && f.threshold != null && kpi &&
        <div className="muted small af-help">Fires when the value is {f.condition} {fmtKpi(kpi.unit, f.threshold)}.</div>}
      {units.length > 1 && (
        <div className="af-row"><span>For</span>
          <div className="af-units">
            {units.map((u) => (
              <label key={u.id} className="af-check"><input type="checkbox" checked={f.scope_ids.includes(u.id)}
                onChange={() => set({ scope_ids: toggle(f.scope_ids, u.id) })} /> {u.name && u.name !== u.id ? `${u.id} ${u.name}` : u.id}</label>
            ))}
            <div className="muted small">{f.scope_ids.length ? '' : `None ticked = all your ${words.units}.`}</div>
          </div>
        </div>
      )}
      {units.length > 1 && f.scope_ids.length !== 1 && (
        <div className="af-row"><span>Check</span>
          <div className="segmented" role="radiogroup" aria-label="Check each or overall">
            <button type="button" role="radio" aria-checked={f.combine === 'each'} className={f.combine === 'each' ? 'on' : ''}
                    onClick={() => set({ combine: 'each' })}>{`Each ${words.unit}`}</button>
            <button type="button" role="radio" aria-checked={f.combine === 'overall'} className={f.combine === 'overall' ? 'on' : ''}
                    onClick={() => set({ combine: 'overall' })}>Overall</button>
          </div>
        </div>
      )}
      <label className="af-row"><span>Over</span>
        <div className="af-inline">
          <span className="muted small">the latest</span>
          <input type="number" min={1} max={26} value={f.window_periods} className="af-num" aria-label={`Number of ${words.periods}`}
                 onChange={(e) => set({ window_periods: Math.max(1, Math.min(26, Number(e.target.value) || 1)) })} />
          <span className="muted small">{f.window_periods === 1 ? words.period : words.periods}{change ? `, compared with the ${f.window_periods === 1 ? words.period : words.periods} before` : ''}</span>
        </div>
      </label>
      <label className="af-row"><span>Check it</span>
        <select value={f.cadence} onChange={(e) => set({ cadence: e.target.value as AlertFields['cadence'] })}>
          {(options?.cadences ?? []).map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
        </select>
      </label>
      <div className="af-row"><span>Tell me</span>
        <div className="af-units">
          {(['in_app', 'email', 'chat'] as AlertChannel[]).map((c) => {
            const ch = options?.channels[c]
            const on = c === 'in_app' || f.channels.includes(c)
            return (
              <label key={c} className="af-check" title={ch?.reason ?? ''}>
                <input type="checkbox" checked={on} disabled={c === 'in_app' || (!ch?.available && !on)}
                       onChange={() => set({ channels: toggle(f.channels, c) })} /> {CHANNEL_LABEL[c]}
                {!ch?.available && c !== 'in_app' && <span className="muted small"> · {ch?.reason}</span>}
              </label>
            )
          })}
        </div>
      </div>
      <label className="af-row"><span>Name</span>
        <input type="text" maxLength={160} value={f.name} placeholder="Optional: a short name" onChange={(e) => set({ name: e.target.value })} />
      </label>
      {error && <div className="error-text small">{error}</div>}
      <div className="af-actions">
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
        <button type="submit" className="btn primary" disabled={saving || !f.kpi_code || (f.condition === 'status' && !f.statuses.length)}>
          {saving ? 'Saving and checking…' : rule ? 'Save' : 'Create alert'}</button>
      </div>
      <p className="muted small">Saving checks the alert against the latest data right away.</p>
    </form>
  )
}
