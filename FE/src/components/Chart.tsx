import { useEffect, useRef, useState } from 'react'
import { downloadCsv, slug } from '../csv'
import type { ChartBlock, CitationBlock } from '../types'
import { ChartIcon, DownloadIcon, InfoIcon, TableIcon } from './Icons'

/*
 * Renders an LLM-authored Vega-Lite spec (from the Visualization Designer agent) with vega-embed.
 *   - The spec references data BY NAME (e.g. "D1"); we attach the real rows of those sources here,
 *     so the picture is always the data the answer cites.
 *   - Presentation comes from our theme (validated dataviz palette, light + dark), not from the model.
 *   - External data loading is disabled; vega + vega-lite are lazy-loaded on first chart.
 */

const PALETTE = {
  light: { series: ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17'],
           surface: '#ffffff', ink: '#1d1d1b', ink2: '#55534e', muted: '#8a877f', grid: '#ecebe7', axis: '#6f6c65' },
  dark: { series: ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23'],
          surface: '#1e1f1c', ink: '#ecebe6', ink2: '#c3c1b9', muted: '#8d8b84', grid: '#2b2c28', axis: '#9a978f' },
}

function theme(dark: boolean) {
  const c = dark ? PALETTE.dark : PALETTE.light
  const font = 'Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif'
  return {
    background: 'transparent',
    font,
    view: { stroke: null },
    range: { category: c.series },
    mark: { tooltip: true, color: c.series[0] },     // hover layer by default; single series = slot 1
    axis: { labelColor: c.axis, titleColor: c.ink2, labelFontSize: 11.5, titleFontSize: 12, titleFontWeight: 500,
            gridColor: c.grid, gridWidth: 1, domainColor: c.grid, tickColor: c.grid, labelPadding: 6 },
    axisX: { grid: false, labelAngle: 0, labelOverlap: 'greedy', labelLimit: 140 },
    axisY: { domain: false, ticks: false },
    legend: { labelColor: c.ink2, titleColor: c.ink2, labelFontSize: 12, titleFontSize: 12, orient: 'top',
              symbolStrokeWidth: 2 },
    title: { color: c.ink, fontSize: 13.5, fontWeight: 600, anchor: 'start', subtitleColor: c.muted, offset: 10 },
    header: { labelColor: c.ink2, titleColor: c.ink2 },
    line: { strokeWidth: 2, strokeCap: 'round', strokeJoin: 'round' },
    point: { size: 64, filled: true, stroke: c.surface, strokeWidth: 2 },
    bar: { cornerRadiusEnd: 4 },
    rule: { color: c.ink2, strokeWidth: 1.25, opacity: 0.8 },
    text: { color: c.ink2, fontSize: 11 },
    scale: { bandPaddingInner: 0.35 },
  }
}

function useDarkMode() {
  const q = '(prefers-color-scheme: dark)'
  const [dark, setDark] = useState(() => window.matchMedia(q).matches)
  useEffect(() => {
    const m = window.matchMedia(q)
    const on = () => setDark(m.matches)
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [])
  return dark
}

export function Chart({ chart, sources }: { chart: ChartBlock; sources: CitationBlock[] }) {
  const el = useRef<HTMLDivElement>(null)
  const [view, setView] = useState<'chart' | 'table'>('chart')
  const [error, setError] = useState<string | null>(null)
  const [menu, setMenu] = useState(false)
  const viewRef = useRef<{ toImageURL: (type: string, scale?: number) => Promise<string> } | null>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const dark = useDarkMode()

  useEffect(() => {            // close the download menu on outside click / Esc
    if (!menu) return
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !menuRef.current?.contains(e.target as Node)) setMenu(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', close)
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close) }
  }, [menu])
  const data = sources.filter((s) => s.id && s.result)

  useEffect(() => {
    if (view !== 'chart' || !el.current || !chart.spec) return
    let cancelled = false
    let result: { finalize: () => void } | null = null
    ;(async () => {
      const [{ default: embed }, vega] = await Promise.all([import('vega-embed'), import('vega')])
      const datasets = Object.fromEntries(data.map((s) => [s.id!, s.result!.rows]))
      const spec = { ...chart.spec, datasets, title: undefined,
                     autosize: { type: 'fit', contains: 'padding', resize: true } }
      const loader = vega.loader()
      loader.load = () => Promise.reject(new Error('External data loading is disabled'))
      try {
        const r = await embed(el.current!, spec as never, {
          renderer: 'svg', config: theme(dark) as never, loader,
          actions: false,
          tooltip: { theme: dark ? 'dark' : 'light' },
        })
        if (cancelled) r.finalize()
        else { result = r; viewRef.current = r.view; setError(null) }
      } catch (e) {
        if (!cancelled) setError((e as Error).message)
      }
    })()
    return () => { cancelled = true; viewRef.current = null; result?.finalize() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chart, view, dark, data.length])

  if (!chart.spec) return null          // legacy chart blocks (pre Vega-Lite) are not rendered

  const name = slug(chart.title)
  const exportImage = async (type: 'svg' | 'png') => {
    setMenu(false)
    const url = await viewRef.current?.toImageURL(type, type === 'png' ? 2 : 1)
    if (!url) return
    const a = Object.assign(document.createElement('a'), { href: url, download: `${name}.${type}` })
    document.body.appendChild(a)
    a.click()
    a.remove()
  }
  const exportCsv = () => {
    setMenu(false)
    for (const s of data) downloadCsv(`${s.id}-${slug(s.title ?? chart.title)}.csv`, s.result!.columns, s.result!.rows)
  }
  const about = [chart.description, `Data: ${chart.source_ids?.join(', ')}`].filter(Boolean).join(' · ')

  return (
    <figure className="chart-card">
      <div className="chart-top">
        <figcaption>
          <span className="chart-title">{chart.title}</span>
          <span className="info" tabIndex={0} aria-label="About this chart">
            <InfoIcon />
            <span className="info-pop" role="tooltip">{about}</span>
          </span>
        </figcaption>
        <div className="chart-tools">
          <button type="button" className={`icon-btn ${view === 'chart' ? 'on' : ''}`} onClick={() => setView('chart')}
                  title="Chart" aria-label="Chart view"><ChartIcon /></button>
          <button type="button" className={`icon-btn ${view === 'table' ? 'on' : ''}`} onClick={() => setView('table')}
                  title="Table" aria-label="Table view" disabled={!data.length}><TableIcon /></button>
          <div className="dl" ref={menuRef}>
            <button type="button" className="icon-btn" onClick={() => setMenu(!menu)} title="Download"
                    aria-label="Download" aria-haspopup="menu"><DownloadIcon /></button>
            {menu && (
              <div className="dl-menu" role="menu">
                {view === 'chart' ? (
                  <>
                    <button type="button" role="menuitem" onClick={() => exportImage('svg')}>SVG</button>
                    <button type="button" role="menuitem" onClick={() => exportImage('png')}>PNG</button>
                  </>
                ) : (
                  <button type="button" role="menuitem" onClick={exportCsv}>CSV</button>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
      {view === 'chart' ? (
        <>
          <div className="vega-host" ref={el} />
          {error && <div className="error-text small">Couldn't render this chart: {error}</div>}
        </>
      ) : (
        data.map((s) => (
          <div key={s.id} className="table-wrap preview">
            <table>
              <thead><tr>{s.result!.columns.map((k) => <th key={k}>{k}</th>)}</tr></thead>
              <tbody>
                {s.result!.rows.map((r, i) => (
                  <tr key={i}>{s.result!.columns.map((k) => <td key={k}>{r[k] == null ? '' : String(r[k])}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        ))
      )}
    </figure>
  )
}
