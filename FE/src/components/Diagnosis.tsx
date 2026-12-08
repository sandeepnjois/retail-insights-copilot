import { lazy, Suspense, useEffect, useMemo, useRef, useState, type MutableRefObject } from 'react'
import { fmtDelta, fmtValue, layout, pathView, pct, RELATION_HELP, STATUS_HELP, STATUS_LABEL, tone } from '../driverTree'
import type { Breakdown, CitationBlock, Diagnosis, DiagnosisNode } from '../types'
import { slug } from '../csv'
import type { TreeExporter } from './DriverTreeCanvas'
import { CloseIcon, DownloadIcon, ExpandIcon } from './Icons'
import { uc, w } from '../usecase'

/*
 * A driver-tree diagnosis under an answer: how the Diagnostic Analyst's walk explained the KPI move.
 *   header      why the KPI moved: scope, focus period, the baseline it was compared with, the tree
 *   stat row    the KPI against its baseline, the change, plan and the other baselines
 *   chips       the root causes (click to select), the KPI against the other baselines and the plan
 *   diagram     the walked tree (React Flow, lazy-loaded): path bold, offsets amber, influence dashed
 *   detail      the selected node: numbers, the persona's guidance, where the move sits (segments), knowledge references
 */

const Canvas = lazy(() => import('./DriverTreeCanvas'))

const CONFIDENCE_HELP: Record<string, string> = {
  high: 'An arithmetic link that carries a large share of the change.',
  medium: 'Arithmetic, or an influence link backed by concentration or period-by-period co-movement.',
  low: 'An influence link with weak supporting evidence: treat as a lead to check.',
}

function Segments({ bd, unit }: { bd: Breakdown; unit: DiagnosisNode['unit'] }) {
  const max = Math.max(...bd.items.map((i) => Math.abs(i.contribution)), 1e-9)
  return (
    <div className="dtree-seg">
      <div className="dtree-seg-head">By {bd.label.toLowerCase()}{bd.filters.length ? ` within ${bd.filters.map((f) => f[1]).join(', ')}` : ''}</div>
      {bd.items.slice(0, 5).map((i) => (
        <div key={i.segment} className={`dtree-seg-row ${i.other ? 'is-other' : ''}`}>
          <span className="dtree-seg-name clamp" title={i.segment}>{i.segment}</span>
          <span className="dtree-seg-bar"><span className={i.contribution * Math.sign(bd.total_change || 1) >= 0 ? 'with' : 'against'}
                                              style={{ width: `${(Math.abs(i.contribution) / max) * 100}%` }} /></span>
          <span className="dtree-seg-num">{fmtDelta(unit, i.contribution)}</span>
          <span className="dtree-seg-share muted">{i.share_of_movement != null ? pct(i.share_of_movement) : ''}</span>
          {i.value != null && i.baseline != null && i.weight != null
            ? <span className="dtree-seg-val muted small">{fmtValue(unit, i.value)} vs {fmtValue(unit, i.baseline)}</span>
            : <span className="dtree-seg-val" />}
        </div>
      ))}
    </div>
  )
}

function NodeDetail({ n, byId }: { n: DiagnosisNode; byId: Map<string, DiagnosisNode> }) {
  const effect = n.relation === 'mix' || n.relation === 'rate'
  const unit = effect ? n.parent_unit ?? n.unit : n.unit
  const parent = n.parent ? byId.get(n.parent) : undefined
  const blueprint = n.status === 'blueprint'
  return (
    <div className="dtree-detail">
      <div className="dtree-detail-head">
        <strong>{n.label}</strong>
        {!blueprint && <span className={`dtree-status st-${n.status}`} title={STATUS_HELP[n.status]}>{STATUS_LABEL[n.status]}</span>}
        {n.kpi && <span className="dtree-kpi">{n.kpi}</span>}
        {parent && n.op && <span className="muted small">{RELATION_HELP[n.op] ?? ''} ({parent.label})</span>}
      </div>
      {!blueprint && (
        <div className="dtree-facts">
          {!effect && <div><span className="muted small">Value</span>{fmtValue(unit, n.value)}</div>}
          {!effect && <div><span className="muted small">Baseline</span>{fmtValue(unit, n.baseline)}</div>}
          <div><span className="muted small">{effect ? 'Effect' : 'Change'}</span>{fmtDelta(unit, effect ? n.contribution : n.delta)}
            {!effect && n.pct_change != null && n.unit !== 'percent' ? ` (${n.pct_change > 0 ? '+' : ''}${n.pct_change.toFixed(1)}%)` : ''}</div>
          {!effect && n.contribution != null && parent && <div><span className="muted small">Worth, on {parent.label.toLowerCase()}</span>{fmtDelta(parent.unit, n.contribution)}</div>}
          {n.share != null && n.relation !== 'influence' && <div><span className="muted small">Share of parent’s change</span>{pct(n.share)}</div>}
          {n.share_of_root != null && n.relation !== 'root' && <div><span className="muted small">Share of the top-level change</span>{pct(n.share_of_root)}</div>}
          {n.corr != null && <div title={`${w('period', true)}-by-${uc.words.period} correlation with the parent, signed by the expected effect: positive means they moved the way the tree expects`}><span className="muted small">Co-movement by {uc.words.period}</span>{n.corr > 0 ? '+' : ''}{n.corr.toFixed(2)}</div>}
        </div>
      )}
      {n.hotspot && (
        <p className="dtree-hot-line">Concentrated in <strong>{n.hotspot.segment}</strong> ({n.hotspot.label.toLowerCase()}, {pct(n.hotspot.share)} of the movement)
          {n.hotspot.within && <>, and within it <strong>{n.hotspot.within.segment}</strong> ({pct(n.hotspot.within.share)})</>}.</p>
      )}
      {n.guidance && <p className="dtree-guidance"><span className="muted small">How to read it</span>{n.guidance}</p>}
      {n.description && <p className="muted small">{n.description}</p>}
      {!!n.knowledge_refs?.length && <div className="dtree-refs">{n.knowledge_refs.map((r) => <span key={r} className="pill pill-kb">{r}</span>)}</div>}
      {!blueprint && !!n.segments?.length && (() => {
        // the breakdown that explains most (and the drill inside its hotspot) first; the others on request
        const main = n.segments.filter((bd, i) => i === 0 || bd.filters.length > 0)
        const rest = n.segments.filter((bd) => !main.includes(bd))
        return (
          <>
            <div className="dtree-segs">{main.map((bd) => <Segments key={bd.dimension + bd.filters.join()} bd={bd} unit={unit ?? 'decimal'} />)}</div>
            {rest.length > 0 && (
              <details className="dtree-more"><summary className="muted small">Also by {rest.map((bd) => bd.label.toLowerCase()).join(', ')}</summary>
                <div className="dtree-segs">{rest.map((bd) => <Segments key={bd.dimension + bd.filters.join()} bd={bd} unit={unit ?? 'decimal'} />)}</div>
              </details>
            )}
          </>
        )
      })()}
      {blueprint && !!n.segments_by?.length && <p className="muted small">Breaks down by {n.segments_by.join(', ').replace(/_/g, ' ')}.</p>}
    </div>
  )
}

/** The diagram + detail for a set of nodes (a diagnosis, or a tree's blueprint on the admin screen). */
export function TreeView({ nodes, initial, blueprint = false, large = false, pathOnly = false, exportRef }: {
  nodes: DiagnosisNode[]; initial?: string; blueprint?: boolean; large?: boolean; pathOnly?: boolean
  exportRef?: MutableRefObject<TreeExporter | null>
}) {
  const start = initial ?? nodes[0]?.id ?? null
  const [sel0, setSel] = useState<{ start: string | null; id: string | null }>({ start, id: start })
  if (sel0.start !== start) setSel({ start, id: start })          // a root-cause chip (or a new tree) picks a node
  const selected = sel0.start === start ? sel0.id : start
  const setSelected = (id: string) => setSel({ start, id })
  const shown = useMemo(() => (pathOnly ? pathView(nodes) : nodes), [nodes, pathOnly])
  const byId = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes])
  const { height } = layout(shown)
  // in the chat the nodes keep a readable size (85-100%), so the box grows with the tree's depth, up to a limit;
  // full screen takes the room there is and fits the tree
  const h = large ? Math.max(420, window.innerHeight - 250) : Math.max(260, Math.min(640, height * 0.85 + 60))
  const sel = selected ? byId.get(selected) : undefined
  return (
    <div className={`dtree-view ${large ? 'is-large' : ''}`}>
      <Suspense fallback={<div className="dtree-canvas dtree-loading muted small" style={{ height: h }}>Drawing the tree…</div>}>
        <Canvas key={`${pathOnly}-${shown.length}-${large}`} nodes={shown} selected={selected} onSelect={setSelected}
                height={h} blueprint={blueprint} large={large} focusId={initial} exportRef={exportRef} />
      </Suspense>
      {sel && <NodeDetail n={sel} byId={byId} />}
    </div>
  )
}

/** The headline without the path texts (the chips and the diagram carry those). */
function shortHeadline(h: string): string {
  const cut = h.search(/\. (Root causes?:|Working against it:|None of the tree)/)
  return cut > 0 ? `${h.slice(0, cut)}.` : h
}

function DiagnosisBody({ d, large, pathOnly, initial, onPick, exportRef }: {
  d: Diagnosis; large?: boolean; pathOnly: boolean; initial: string; onPick: (id: string) => void
  exportRef?: MutableRefObject<TreeExporter | null>
}) {
  const root = d.nodes[0]
  const others = (d.comparisons ?? []).filter((c) => !c.used)
  const byId = new Map(d.nodes.map((n) => [n.id, n]))
  const t = root ? tone(root, byId) : 0
  return (
    <>
      {root?.value != null
        ? (
          <div className="dtree-stat" title={d.headline}>
            <span className="dtree-stat-value">{fmtValue(root.unit, root.value)}</span>
            <span className="muted">vs {fmtValue(root.unit, root.baseline)}</span>
            {root.delta != null && <span className={`dtree-stat-delta tone-${t}`}>{fmtDelta(root.unit, root.delta)}</span>}
            {d.plan?.attainment_pct != null && <span className="dtree-stat-extra muted" title="Plan for the same period and scope">{d.plan.attainment_pct.toFixed(1)}% of plan</span>}
            {others.map((c) => (
              <span key={c.baseline} className="dtree-stat-extra muted" title={`${root.label}: ${fmtValue(root.unit, c.value)} vs ${fmtValue(root.unit, c.baseline_value)}`}>
                vs {c.label}: <strong className={`dir-${c.direction}`}>{c.direction === 'flat' ? 'flat' : fmtDelta(root.unit, c.delta)}</strong>
              </span>
            ))}
          </div>
        )
        : <p className="dtree-headline" title={d.headline}>{shortHeadline(d.headline)}</p>}
      <div className="dtree-chips">
        {d.root_causes.map((c) => (
          <button key={c.node_id} type="button" className={`dtree-cause ${c.role === 'offsetting' ? 'is-offsetting' : ''} ${initial === c.node_id ? 'on' : ''}`}
                  title={`${c.path_text}\nConfidence ${c.confidence}: ${CONFIDENCE_HELP[c.confidence]}`} onClick={() => onPick(c.node_id)}>
            <span className="dtree-cause-kind">{c.role === 'offsetting' ? 'Offsetting' : 'Root cause'}</span>
            {c.label}{c.hotspot ? <span className="muted"> · {c.hotspot.within?.segment ?? c.hotspot.segment}</span> : null}
            <span className={`dtree-conf conf-${c.confidence}`}>{c.confidence}</span>
          </button>
        ))}
        {!d.root_causes.length && <span className="muted small">No driver moved enough to explain the change.</span>}
      </div>
      {root?.value == null && (others.length > 0 || d.plan) && (
        <div className="dtree-compare muted small">
          {d.plan && <span title={`Plan for the same period and ${uc.words.units}`}>{d.plan.attainment_pct != null ? `${d.plan.attainment_pct.toFixed(1)}% of plan` : `plan ${fmtValue(root?.unit, d.plan.value)}`}</span>}
          {others.map((c) => (
            <span key={c.baseline} title={`${root?.label}: ${fmtValue(root?.unit, c.value)} vs ${fmtValue(root?.unit, c.baseline_value)}`}>
              vs {c.label}: <strong className={`dir-${c.direction}`}>{c.direction === 'flat' ? 'flat' : fmtDelta(root?.unit, c.delta)}</strong>
            </span>
          ))}
        </div>
      )}
      <TreeView nodes={d.nodes} initial={initial} large={large} pathOnly={pathOnly} exportRef={exportRef} />
      <div className="dtree-legend muted small">
        <span><i className="lg lg-path" /> walked path</span><span><i className="lg lg-offset" /> offsetting</span>
        <span><i className="lg lg-infl" /> influence (evidence)</span><span><i className="lg lg-faded" /> not walked</span>
        <span>· {large ? 'scroll to zoom, drag to pan' : 'drag to pan · click a node for details'}</span>
        {d.period.note && <span>· {d.period.note}</span>}
        {d.baseline_scaled && <span>· baseline totals scaled to the focus period’s length</span>}
      </div>
    </>
  )
}

/** Download the diagram as PNG or SVG (the same menu as the chart cards). */
function TreeDownload({ exportRef, name }: { exportRef: MutableRefObject<TreeExporter | null>; name: string }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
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
  const save = async (format: 'png' | 'svg') => {
    setOpen(false)
    setBusy(true)
    try { await exportRef.current?.(format, name) } finally { setBusy(false) }
  }
  return (
    <div className="dl" ref={ref}>
      <button type="button" className="icon-btn" onClick={() => setOpen(!open)} title="Download image" aria-label="Download image"
              aria-haspopup="menu" disabled={busy}>{busy ? <span className="spinner" /> : <DownloadIcon />}</button>
      {open && (
        <div className="dl-menu" role="menu">
          <button type="button" role="menuitem" onClick={() => save('svg')}>SVG</button>
          <button type="button" role="menuitem" onClick={() => save('png')}>PNG</button>
        </div>
      )}
    </div>
  )
}

/** The card shown under an answer for a `diagnosis` source (or any Diagnosis object, e.g. an admin test run). */
export function DiagnosisCard({ source, diagnosis, title }: { source?: CitationBlock; diagnosis?: Diagnosis; title?: string }) {
  const d = diagnosis ?? source?.tree
  const firstCause = d?.root_causes.find((c) => c.role === 'explains') ?? d?.root_causes[0]
  const [pick, setPick] = useState<string>(firstCause?.node_id ?? d?.nodes[0]?.id ?? '')
  const [pathOnly, setPathOnly] = useState(true)
  const [full, setFull] = useState(false)
  const inlineExport = useRef<TreeExporter | null>(null)
  const fullExport = useRef<TreeExporter | null>(null)
  useEffect(() => {
    if (!full) return
    const key = (e: KeyboardEvent) => e.key === 'Escape' && setFull(false)
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [full])
  if (!d?.nodes?.length) return null
  const root = d.nodes[0]
  const moved = root?.delta == null || Math.abs(root.delta) < 1e-9 ? 'held' : root.delta > 0 ? 'rose' : 'fell'
  const heading = title ?? (root ? `Why ${root.label} ${moved}` : 'Driver tree diagnosis')
  const units = (d.period.focus.scope ?? []).join(', ')
  const sub = [units, d.period.focus.label, `compared with ${d.period.baseline.label}`].filter(Boolean).join(' · ')
  const treeName = `${d.tree.name} v${d.tree.version}`
  const name = slug(`${d.tree.name} ${d.period.focus.label} ${units}`)
  const wholeTree = (
    <div className="segmented dtree-view-switch" role="radiogroup" aria-label="Tree view">
      <button type="button" role="radio" aria-checked={pathOnly} className={pathOnly ? 'on' : ''} onClick={() => setPathOnly(true)}
              title="Only the branches the walk followed">Path</button>
      <button type="button" role="radio" aria-checked={!pathOnly} className={pathOnly ? '' : 'on'} onClick={() => setPathOnly(false)}
              title="Every branch, including the ones the walk did not need">Whole tree</button>
    </div>
  )
  return (
    <figure className="chart-card dtree-card">
      <div className="dtree-head">
        <figcaption className="dtree-titles">
          <span className="dtree-title">
            <span className="chart-title">{heading}</span>
            {source?.id ? <span className="cite cite-D dtree-cite">{source.id}</span> : null}
          </span>
          <span className="dtree-sub muted small">{sub}<span className="dtree-tree-name"> · {treeName}</span></span>
        </figcaption>
        <div className="chart-tools">
          {wholeTree}
          <TreeDownload exportRef={inlineExport} name={name} />
          <button type="button" className="icon-btn" onClick={() => setFull(true)} title="Full screen" aria-label="Full screen"><ExpandIcon /></button>
        </div>
      </div>
      <DiagnosisBody d={d} pathOnly={pathOnly} initial={pick} onPick={setPick} exportRef={inlineExport} />
      {full && (
        <div className="fs-backdrop" onMouseDown={() => setFull(false)}>
          <div className="fs-panel dtree-fs" role="dialog" aria-modal="true" aria-label={heading} onMouseDown={(e) => e.stopPropagation()}>
            <header className="fs-head">
              <div className="fs-titles"><div className="chart-title">{heading}</div><div className="muted small">{sub} · {treeName}</div></div>
              <div className="chart-tools">
                {wholeTree}
                <span className="tool-sep" />
                <TreeDownload exportRef={fullExport} name={name} />
                <button type="button" className="icon-btn" onClick={() => setFull(false)} title="Close (Esc)" aria-label="Close"><CloseIcon /></button>
              </div>
            </header>
            <div className="dtree-fs-body"><DiagnosisBody d={d} large pathOnly={pathOnly} initial={pick} onPick={setPick} exportRef={fullExport} /></div>
          </div>
        </div>
      )}
    </figure>
  )
}
