import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { theme, useDarkMode } from '../chartTheme'
import { downloadCsv, slug } from '../csv'
import type { ChartBlock, CitationBlock } from '../types'
import { ChartIcon, CloseIcon, DownloadIcon, ExpandIcon, InfoIcon, TableIcon } from './Icons'

/*
 * Renders an LLM-authored Vega-Lite spec (from the Visualization Designer agent) with vega-embed.
 *   - The spec references data BY NAME (e.g. "D1"); the real rows of those sources are attached here,
 *     so the picture is always the data the answer cites.
 *   - Presentation comes from our theme (validated dataviz palette, light + dark), not from the model.
 *   - External data loading is disabled; vega + vega-lite are lazy-loaded on first chart.
 *   - Full-screen view adds zoom (buttons / wheel / keys) and drag-to-pan.
 */

type VegaView = { toImageURL: (type: string, scale?: number) => Promise<string> }

/** Embed the chart into `host`; re-fit whenever the container's width changes. */
function useVega(host: RefObject<HTMLDivElement | null>, chart: ChartBlock, sources: CitationBlock[],
                 opts: { active: boolean; height?: number; large?: boolean }) {
  const [error, setError] = useState<string | null>(null)
  const viewRef = useRef<VegaView | null>(null)
  const dark = useDarkMode()
  const data = sources.filter((s) => s.id && s.result)

  useEffect(() => {
    const el = host.current
    if (!opts.active || !el || !chart.spec) return
    let cancelled = false
    let result: { finalize: () => void } | null = null
    let ro: ResizeObserver | null = null
    ;(async () => {
      const [{ default: embed }, vega] = await Promise.all([import('vega-embed'), import('vega')])
      const datasets = Object.fromEntries(data.map((s) => [s.id!, s.result!.rows]))
      const spec = { ...chart.spec, datasets, title: undefined,
                     ...(opts.height ? { height: opts.height } : {}),
                     autosize: { type: 'fit', contains: 'padding', resize: true } }
      const loader = vega.loader()
      loader.load = () => Promise.reject(new Error('External data loading is disabled'))
      try {
        const r = await embed(el, spec as never, {
          renderer: 'svg', config: theme(dark, opts.large) as never, loader, actions: false,
          tooltip: { theme: dark ? 'dark' : 'light' },
        })
        if (cancelled) { r.finalize(); return }
        result = r
        viewRef.current = r.view as unknown as VegaView
        setError(null)
        // width "container" only reacts to window resizes; follow the container itself so the chart never
        // overflows its column (e.g. when a vertical scrollbar appears after an answer renders).
        let last = el.clientWidth
        ro = new ResizeObserver(() => {
          if (Math.abs(el.clientWidth - last) < 2) return
          last = el.clientWidth
          window.dispatchEvent(new Event('resize'))
        })
        ro.observe(el)
      } catch (e) {
        if (!cancelled) setError((e as Error).message)
      }
    })()
    return () => { cancelled = true; ro?.disconnect(); viewRef.current = null; result?.finalize() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chart, opts.active, opts.height, dark, data.length])

  return { viewRef, error }
}

async function exportImage(view: VegaView | null, type: 'svg' | 'png', name: string) {
  const url = await view?.toImageURL(type, type === 'png' ? 2 : 1)
  if (!url) return
  const a = Object.assign(document.createElement('a'), { href: url, download: `${name}.${type}` })
  document.body.appendChild(a)
  a.click()
  a.remove()
}

/** Download icon for charts: SVG / PNG menu (tables download CSV directly, without a menu). */
function ImageDownload({ view, name }: { view: () => VegaView | null; name: string }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !ref.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', close)
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close) }
  }, [open])
  return (
    <div className="dl" ref={ref}>
      <button type="button" className="icon-btn" onClick={() => setOpen(!open)} title="Download image"
              aria-label="Download image" aria-haspopup="menu"><DownloadIcon /></button>
      {open && (
        <div className="dl-menu" role="menu">
          <button type="button" role="menuitem" onClick={() => { setOpen(false); exportImage(view(), 'svg', name) }}>SVG</button>
          <button type="button" role="menuitem" onClick={() => { setOpen(false); exportImage(view(), 'png', name) }}>PNG</button>
        </div>
      )}
    </div>
  )
}

/** Full-screen chart with zoom (buttons, wheel, + / − / 0 keys) and drag-to-pan. */
function FullscreenChart({ chart, sources, about, onClose }: {
  chart: ChartBlock; sources: CitationBlock[]; about: string; onClose: () => void
}) {
  const host = useRef<HTMLDivElement>(null)
  const viewport = useRef<HTMLDivElement>(null)
  const [height] = useState(() => Math.max(320, Math.round(window.innerHeight * 0.6)))
  const { viewRef, error } = useVega(host, chart, sources, { active: true, height, large: true })
  const [t, setT] = useState({ k: 1, x: 0, y: 0 })
  const [panning, setPanning] = useState(false)
  const drag = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null)

  const zoomAt = useCallback((factor: number, cx?: number, cy?: number) => {
    setT((p) => {
      const k = Math.min(6, Math.max(0.5, p.k * factor))
      const r = viewport.current?.getBoundingClientRect()
      const px = cx ?? (r ? r.width / 2 : 0), py = cy ?? (r ? r.height / 2 : 0)
      return { k, x: px - ((px - p.x) * k) / p.k, y: py - ((py - p.y) * k) / p.k }   // keep the focal point fixed
    })
  }, [])
  const reset = () => setT({ k: 1, x: 0, y: 0 })

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
      else if (e.key === '+' || e.key === '=') zoomAt(1.25)
      else if (e.key === '-') zoomAt(0.8)
      else if (e.key === '0') setT({ k: 1, x: 0, y: 0 })
    }
    document.addEventListener('keydown', key)
    const vp = viewport.current
    const wheel = (e: WheelEvent) => {          // non-passive: zoom the chart instead of scrolling the page
      e.preventDefault()
      const r = vp!.getBoundingClientRect()
      zoomAt(e.deltaY < 0 ? 1.12 : 1 / 1.12, e.clientX - r.left, e.clientY - r.top)
    }
    vp?.addEventListener('wheel', wheel, { passive: false })
    return () => { document.removeEventListener('keydown', key); vp?.removeEventListener('wheel', wheel) }
  }, [onClose, zoomAt])

  return (
    <div className="fs-backdrop" onMouseDown={onClose}>
      <div className="fs-panel" role="dialog" aria-modal="true" aria-label={chart.title} onMouseDown={(e) => e.stopPropagation()}>
        <header className="fs-head">
          <div className="fs-titles">
            <div className="chart-title">{chart.title}</div>
            <div className="muted small">{about}</div>
          </div>
          <div className="chart-tools">
            <button type="button" className="icon-btn" onClick={() => zoomAt(0.8)} title="Zoom out (−)" aria-label="Zoom out">−</button>
            <span className="zoom-level">{Math.round(t.k * 100)}%</span>
            <button type="button" className="icon-btn" onClick={() => zoomAt(1.25)} title="Zoom in (+)" aria-label="Zoom in">+</button>
            <button type="button" className="text-btn" onClick={reset} title="Reset zoom (0)">Reset</button>
            <span className="tool-sep" />
            <ImageDownload view={() => viewRef.current} name={slug(chart.title)} />
            <button type="button" className="icon-btn" onClick={onClose} title="Close (Esc)" aria-label="Close"><CloseIcon /></button>
          </div>
        </header>
        <div ref={viewport} className={`fs-viewport ${panning ? 'is-panning' : ''}`}
             onPointerDown={(e) => {
               drag.current = { x: e.clientX, y: e.clientY, ox: t.x, oy: t.y }
               setPanning(true)
               e.currentTarget.setPointerCapture(e.pointerId)
             }}
             onPointerMove={(e) => {
               const d = drag.current
               if (d) setT((p) => ({ ...p, x: d.ox + e.clientX - d.x, y: d.oy + e.clientY - d.y }))
             }}
             onPointerUp={() => { drag.current = null; setPanning(false) }}
             onDoubleClick={reset}>
          <div className="fs-stage" style={{ transform: `translate(${t.x}px, ${t.y}px) scale(${t.k})` }}>
            <div ref={host} className="vega-host" />
          </div>
          {error && <div className="error-text small">Couldn't render this chart: {error}</div>}
        </div>
        <div className="fs-hint muted small">Scroll to zoom · drag to pan · double-click to reset</div>
      </div>
    </div>
  )
}

const NUMERIC = /^-?\d+(\.\d+)?$/
const ACRONYMS = new Set(['sku', 'id', 'oos', 'atv', 'upt', 'splh', 'kpi', 'sop', 'pct'])
const header = (col: string) =>
  col.split('_').map((w) => (ACRONYMS.has(w) ? w.toUpperCase() : (w[0]?.toUpperCase() ?? '') + w.slice(1))).join(' ')

function cellText(col: string, v: unknown): string {
  if (v == null) return ''
  if (typeof v === 'number' || (typeof v === 'string' && NUMERIC.test(v))) {
    if (/(^|_)(id|week|year|quarter)$/.test(col)) return String(v)          // identifiers: no separators
    const n = Number(v)
    const money = /(sales|cost|value|revenue|price|plan|cogs|amount)/.test(col) && !/(pct|percent|units|count)/.test(col)
    const s = n.toLocaleString(undefined, { maximumFractionDigits: Math.abs(n) >= 100 ? 0 : 2,
                                            minimumFractionDigits: money && Math.abs(n) < 100 ? 2 : 0 })
    return money ? `$${s}` : s
  }
  return String(v)
}

/** Readable result table: human headers, formatted and right-aligned numbers. */
function DataTable({ columns, rows }: { columns: string[]; rows: Record<string, unknown>[] }) {
  const numeric = columns.map((c) => rows.length > 0 && rows.every((r) =>
    r[c] == null || typeof r[c] === 'number' || (typeof r[c] === 'string' && NUMERIC.test(r[c] as string))))
  return (
    <div className="table-wrap preview">
      <table>
        <thead><tr>{columns.map((c, i) => <th key={c} className={numeric[i] ? 'num' : ''}>{header(c)}</th>)}</tr></thead>
        <tbody>
          {rows.map((r, j) => (
            <tr key={j}>{columns.map((c, i) => <td key={c} className={numeric[i] ? 'num' : ''}>{cellText(c, r[c])}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** One data card per result: Table / Chart tabs, default chosen by the Visualization Designer. */
export function Chart({ chart, sources }: { chart: ChartBlock; sources: CitationBlock[] }) {
  const host = useRef<HTMLDivElement>(null)
  const hasChart = !!chart.spec
  const [view, setView] = useState<'chart' | 'table'>(hasChart ? (chart.default_view ?? 'chart') : 'table')
  const [full, setFull] = useState(false)
  const data = sources.filter((s) => s.id && s.result)
  const { viewRef, error } = useVega(host, chart, sources, { active: hasChart && view === 'chart' })

  if (!hasChart && !data.length) return null       // legacy blocks without spec or data

  const name = slug(chart.title)
  const exportCsv = () => {
    for (const s of data) downloadCsv(`${s.id}-${slug(s.title ?? chart.title)}.csv`, s.result!.columns, s.result!.rows)
  }
  const about = [chart.description, `Data: ${chart.source_ids?.join(', ')}`].filter(Boolean).join(' · ')

  return (
    <figure className="chart-card">
      <div className="chart-top">
        <figcaption className="chart-title">{chart.title}</figcaption>
        <div className="chart-tools">
          <button type="button" className={`icon-btn ${view === 'table' ? 'on' : ''}`} onClick={() => setView('table')}
                  title="Table" aria-label="Table view" disabled={!data.length}><TableIcon /></button>
          {hasChart && (
            <button type="button" className={`icon-btn ${view === 'chart' ? 'on' : ''}`} onClick={() => setView('chart')}
                    title="Chart" aria-label="Chart view"><ChartIcon /></button>
          )}
          {view === 'chart'
            ? <ImageDownload view={() => viewRef.current} name={name} />
            : <button type="button" className="icon-btn" onClick={exportCsv} title="Download CSV" aria-label="Download CSV">
                <DownloadIcon />
              </button>}
          {hasChart && (
            <button type="button" className="icon-btn" onClick={() => setFull(true)} title="Full screen"
                    aria-label="Full screen" disabled={view !== 'chart'}><ExpandIcon /></button>
          )}
          <span className="info" tabIndex={0} aria-label="About this data">
            <InfoIcon />
            <span className="info-pop" role="tooltip">{about}</span>
          </span>
        </div>
      </div>
      {view === 'chart' ? (
        <>
          <div className="vega-host" ref={host} />
          {error && <div className="error-text small">Couldn't render this chart: {error}</div>}
        </>
      ) : (
        data.map((s) => <DataTable key={s.id} columns={s.result!.columns} rows={s.result!.rows} />)
      )}
      {full && <FullscreenChart chart={chart} sources={sources} about={about} onClose={() => setFull(false)} />}
    </figure>
  )
}
