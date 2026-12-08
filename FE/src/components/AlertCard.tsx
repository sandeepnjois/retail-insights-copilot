/*
 * The card under an answer that set or changed an alert: the governed rule in words, what its first check found and
 * quick actions (check now, pause or resume, open the Alerts panel).
 */
import { useState } from 'react'
import { alertsApi, ApiError } from '../api'
import { alertsChanged, isBreach, openAlerts, STATUS_LABEL, statusClass, valueText } from '../alerts'
import type { AlertBlock, AlertCheck } from '../types'
import { BellIcon } from './Icons'

const ACTION_LABEL: Record<AlertBlock['action'], string> = {
  created: 'Alert set', edited: 'Alert changed', paused: 'Alert paused', resumed: 'Alert on again', deleted: 'Alert deleted',
}

/** The alert a chat answer created or changed: the governed rule in words, its first check, and quick actions. */
export function AlertCard({ alert }: { alert: AlertBlock }) {
  const [enabled, setEnabled] = useState(alert.enabled)
  const [gone, setGone] = useState(alert.action === 'deleted')
  const [check, setCheck] = useState<AlertCheck | null>(alert.check)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const act = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null)
    try { await fn(); alertsChanged() } catch (e) {
      if (e instanceof ApiError && e.status === 404) setGone(true)
      else setError(e instanceof ApiError ? e.message : 'That did not work.')
    } finally { setBusy(false) }
  }
  const status = check?.status
  const unit = alert.kpi.unit
  return (
    <div className={`alert-card ${gone ? 'is-gone' : ''} ${!enabled && !gone ? 'is-paused' : ''}`}>
      <div className="alert-card-head">
        <span className="alert-card-icon" aria-hidden><BellIcon size={15} /></span>
        <span className="alert-card-kind">{gone ? 'Alert deleted' : ACTION_LABEL[alert.action]}</span>
        <strong className="alert-card-name">{alert.name}</strong>
        {!gone && !enabled && <span className="alert-pill is-quiet">Paused</span>}
      </div>
      <p className="alert-card-rule">{alert.description}</p>
      {check && !gone && (
        <div className={`alert-check ${statusClass(status)}`}>
          <span className="alert-pill">{check.event_id ? 'Fired' : STATUS_LABEL[check.status]}</span>
          <span>{check.period?.text ? <><span className="muted">{check.period.text}:</span> </> : null}{check.message}</span>
          {check.values.length > 0 && (
            <div className="alert-values">
              {check.values.slice(0, 8).map((v) => (
                <span key={v.scope_id} className={`alert-value ${isBreach(check, v) ? 'is-breach' : ''}`} title={v.name}>
                  {valueText(v, unit)}
                </span>
              ))}
              {check.values.length > 8 && <span className="muted small">+{check.values.length - 8} more</span>}
            </div>
          )}
        </div>
      )}
      {error && <div className="error-text small">{error}</div>}
      {!gone && (
        <div className="alert-card-actions">
          <button type="button" disabled={busy} onClick={() => act(async () => {
            await alertsApi.edit(alert.rule_id, { enabled: !enabled }); setEnabled(!enabled)
          })}>{enabled ? 'Pause' : 'Resume'}</button>
          <button type="button" disabled={busy} onClick={() => act(async () => {
            const r = await alertsApi.check(alert.rule_id); setCheck(r.check)
          })}>{busy ? 'Checking…' : 'Check now'}</button>
          <button type="button" onClick={() => openAlerts({ tab: 'rules', ruleId: alert.rule_id })}>Your alerts</button>
          {check?.event_id && (
            <button type="button" onClick={() => openAlerts({ tab: 'notifications', eventId: check.event_id ?? undefined })}>
              See the notification</button>
          )}
        </div>
      )}
    </div>
  )
}

export function AlertCards({ alerts }: { alerts: AlertBlock[] }) {
  if (!alerts.length) return null
  return <div className="alert-cards">{alerts.map((a) => <AlertCard key={`${a.rule_id}-${a.action}`} alert={a} />)}</div>
}
