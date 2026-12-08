/*
 * Alerts in the web app: wording shared by the alert card under a chat answer, the Alerts panel (notifications and
 * the person's alert rules) and the admin tab. The rule itself is described by the server (`description`), in the
 * use-case pack's words; here are only values, statuses and times.
 */

import type { AlertCheck, AlertStatus, AlertValue } from './types'
import { currencySymbol } from './usecase'

/** Open the Alerts panel from anywhere (an alert card, a notification link): App listens for this event. */
export const OPEN_ALERTS = 'ric:open-alerts'
export type OpenAlerts = { tab?: 'notifications' | 'rules'; ruleId?: string; eventId?: string }
export const openAlerts = (detail: OpenAlerts = {}) => window.dispatchEvent(new CustomEvent<OpenAlerts>(OPEN_ALERTS, { detail }))
/** Something changed (an alert created in chat, a notification read): the bell refreshes its count. */
export const ALERTS_CHANGED = 'ric:alerts-changed'
export const alertsChanged = () => window.dispatchEvent(new Event(ALERTS_CHANGED))

const int = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const two = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const one = new Intl.NumberFormat('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })

/** A KPI value by the KPI's unit, as the server writes it in messages. */
export function fmtKpi(unit: string, v: number | null | undefined): string {
  if (v == null) return 'n/a'
  if (unit === 'percent') return `${one.format(v)}%`
  if (unit === 'usd') return `${v < 0 ? '-' : ''}${currencySymbol()}${two.format(Math.abs(v))}`
  if (unit === 'count') return int.format(v)
  if (unit === 'bps') return `${int.format(v)} bps`
  return two.format(v)
}

/** What the threshold means for the unit, shown next to its input ("in %", "in $"). */
export function unitHint(unit: string): string {
  return unit === 'percent' ? '%' : unit === 'usd' ? currencySymbol() : unit === 'bps' ? 'bps' : ''
}

export const STATUS_LABEL: Record<AlertStatus, string> = {
  new: 'Not checked yet', ok: 'Not met', firing: 'Met', no_data: 'No data yet', error: 'Could not check',
}
export const statusClass = (s: AlertStatus | undefined) =>
  s === 'firing' ? 'is-firing' : s === 'error' ? 'is-error' : s === 'ok' ? 'is-ok' : 'is-quiet'

/** "S1 4.2%": a unit's value in a check. */
export function valueText(v: AlertValue, unit: string): string {
  const who = v.scope_id === '*' ? 'Overall' : v.scope_id
  return `${who} ${fmtKpi(unit, v.value)}${v.status ? ` · ${v.status}` : ''}`
}

export function isBreach(check: AlertCheck | null | undefined, v: AlertValue): boolean {
  return !!check?.breaches?.some((b) => b.scope_id === v.scope_id) ||
    (check?.status === 'firing' && !check.breaches && check.values.length === 1)
}

/** "just now", "5 min ago", "3 h ago", "2 days ago"; future times as "in 3 h". */
export function relTime(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = (new Date(iso).getTime() - Date.now()) / 1000
  const a = Math.abs(d)
  const t = a < 60 ? '' : a < 3600 ? `${Math.round(a / 60)} min` : a < 86400 ? `${Math.round(a / 3600)} h`
    : `${Math.round(a / 86400)} day${Math.round(a / 86400) === 1 ? '' : 's'}`
  if (!t) return 'just now'
  return d < 0 ? `${t} ago` : `in ${t}`
}

export function whenText(iso: string | null | undefined): string {
  if (!iso) return ''
  return new Date(iso).toLocaleString('en-US', { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
}
