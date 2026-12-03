import { uc } from '../../usecase'
// Number, time and date formatting for the governance screen.

const intFmt = new Intl.NumberFormat('en-US')
const compactFmt = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 })

export const fmtInt = (n: number | null | undefined) => (n == null ? '–' : intFmt.format(Math.round(n)))
export const fmtCompact = (n: number | null | undefined) => (n == null ? '–' : compactFmt.format(n))

export function fmtMs(ms: number | null | undefined): string {
  if (ms == null) return '–'
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`
  return `${(ms / 60_000).toFixed(1)} min`
}

export const fmtPct = (part: number, whole: number) => (whole ? `${Math.round((part / whole) * 100)}%` : '–')

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return '–'
  return new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
}

export function fmtDay(day: string): string {
  return new Date(`${day}T12:00:00`).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

/** yyyy-mm-dd in the browser's timezone. */
export function isoDay(d: Date): string {
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

export type RangePreset = 'today' | '7d' | '30d' | '90d' | 'all'
export const PRESETS: { id: RangePreset; label: string }[] = [
  { id: 'today', label: 'Today' }, { id: '7d', label: '7 days' }, { id: '30d', label: '30 days' },
  { id: '90d', label: '90 days' }, { id: 'all', label: 'All time' },
]

export function rangeFor(p: RangePreset): { from: string; to: string } {
  if (p === 'all') return { from: '', to: '' }
  const days = { today: 1, '7d': 7, '30d': 30, '90d': 90 }[p]
  const to = new Date()
  const from = new Date(to)
  from.setDate(to.getDate() - (days - 1))
  return { from: isoDay(from), to: isoDay(to) }
}

export function presetOf(from: string, to: string): RangePreset | null {
  return PRESETS.find((p) => { const r = rangeFor(p.id); return r.from === from && r.to === to })?.id ?? null
}

export const pretty = (v: unknown) => (typeof v === 'string' ? v : JSON.stringify(v, null, 2))

export const AGENT_LABEL: Record<string, string> = new Proxy<Record<string, string>>({
  copilot: 'Copilot', data_analyst: 'Data Analyst', knowledge_advisor: 'Knowledge Advisor', document_analyst: 'Document Analyst', viz_designer: 'Visualization Designer',
}, { get: (names, key: string) => uc.agents[key] ?? names[key] })
