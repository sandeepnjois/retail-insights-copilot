/*
 * Today's credit balance for the sidebar: what is left, a bar, and when the daily allowance refills.
 */
import type { Credits } from '../types'

const fmt = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1))

/** "12:00 AM" (today) or "Tue 12:00 AM": when the allowance refills, in the browser's time. */
export function refillTime(c: Credits): string {
  const d = new Date(c.resets_at)
  const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  const tomorrow = new Date(); tomorrow.setDate(tomorrow.getDate() + 1)
  return d.toDateString() === new Date().toDateString() || d.toDateString() === tomorrow.toDateString()
    ? time : `${d.toLocaleDateString([], { weekday: 'short' })} ${time}`
}

/** Today's credit balance for the sidebar: what's left, a bar, and when it refills. */
export function CreditsMeter({ credits }: { credits: Credits }) {
  if (credits.unlimited) return null
  const left = credits.remaining_credits
  const pct = Math.max(0, Math.min(100, (left / credits.limit_credits) * 100))
  const tone = credits.exhausted ? 'out' : pct <= 25 ? 'low' : 'ok'
  return (
    <div className={`credits credits-${tone}`}
         title={`${fmt(credits.used_credits)} of ${fmt(credits.limit_credits)} credits used today `
                + `($${credits.used_usd.toFixed(3)} of $${credits.limit_usd.toFixed(2)}). 1 credit = $${credits.usd_per_credit}.`}>
      <div className="credits-head">
        <span>Credits today</span>
        <span className="credits-left">
          {credits.exhausted ? 'Used up' : <><strong>{fmt(left)}</strong> of {fmt(credits.limit_credits)} left</>}
        </span>
      </div>
      <div className="credits-bar" role="meter" aria-valuemin={0} aria-valuemax={credits.limit_credits}
           aria-valuenow={left} aria-label="Credits left today"><i style={{ width: `${pct}%` }} /></div>
      <div className="credits-sub">Refills at {refillTime(credits)}</div>
    </div>
  )
}
