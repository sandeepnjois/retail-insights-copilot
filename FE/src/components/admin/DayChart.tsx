import { useEffect, useRef, useState } from 'react'
import { theme, useDarkMode } from '../../chartTheme'
import type { UsageDay } from '../../types'

// Persona -> fixed categorical slot (identity follows the persona, never its rank or the filter).
const PERSONA_ORDER = ['District Manager', 'Store Manager']

/** Chat turns per day, stacked by persona. Hover a segment for that day's numbers. */
export function DayChart({ rows }: { rows: UsageDay[] }) {
  const host = useRef<HTMLDivElement>(null)
  const dark = useDarkMode()
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const el = host.current
    if (!el || rows.length === 0) return
    let cancelled = false
    let result: { finalize: () => void } | null = null
    const t = theme(dark)
    const surface = dark ? '#1e1f1c' : '#ffffff'
    const domain = [...PERSONA_ORDER, ...new Set(rows.map((r) => r.persona_name).filter((p) => !PERSONA_ORDER.includes(p)))]
    const spec = {
      $schema: 'https://vega.github.io/schema/vega-lite/v6.json',
      data: { values: rows },
      width: 'container', height: 220,
      autosize: { type: 'fit', contains: 'padding', resize: true },
      mark: { type: 'bar', stroke: surface, strokeWidth: 1, cornerRadiusEnd: 0 },   // 2px surface gap between segments
      encoding: {
        x: { field: 'day', type: 'temporal', timeUnit: 'yearmonthdate', title: null,
             axis: { format: '%b %d', labelOverlap: 'greedy' } },
        y: { aggregate: 'sum', field: 'turns', type: 'quantitative', title: 'Chat turns', axis: { tickMinStep: 1 } },
        color: { field: 'persona_name', type: 'nominal', title: null, scale: { domain, range: t.range.category } },
        order: { field: 'persona_name' },
        tooltip: [
          { field: 'day', type: 'temporal', timeUnit: 'yearmonthdate', title: 'Day', format: '%a %b %d' },
          { field: 'persona_name', title: 'Persona' },
          { field: 'turns', title: 'Turns', format: ',' },
          { field: 'errors', title: 'Failed', format: ',' },
          { field: 'avg_latency_ms', title: 'Avg latency (ms)', format: ',.0f' },
        ],
      },
    }
    ;(async () => {
      const { default: embed } = await import('vega-embed')
      try {
        const r = await embed(el, spec as never, { renderer: 'svg', config: t as never, actions: false,
                                                   tooltip: { theme: dark ? 'dark' : 'light' } })
        if (cancelled) r.finalize()
        else { result = r; setError(null) }
      } catch (e) {
        if (!cancelled) setError((e as Error).message)
      }
    })()
    return () => { cancelled = true; result?.finalize() }
  }, [rows, dark])

  if (rows.length === 0) return <div className="empty-chart muted">No chat turns in this range.</div>
  return (
    <>
      <div ref={host} className="day-chart" role="img" aria-label="Chat turns per day by persona" />
      {error && <div className="error-text small">Chart error: {error}</div>}
    </>
  )
}
