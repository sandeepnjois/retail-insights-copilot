/*
 * Admin: a trace as a waterfall, one row per span indented by depth with a bar on the trace's timeline. Spans
 * whose parent has not arrived yet become roots.
 */
import { useMemo, useState } from 'react'
import type { TraceSpan } from '../../types'
import { fmtMs } from './format'

type SpanNode = TraceSpan & { children: SpanNode[]; depth: number; orphan: boolean }

const TYPE_LABEL: Record<string, string> = { AGENT: 'agent', TOOL: 'tool', CHAT_MODEL: 'llm', LLM: 'llm' }

/** Spans -> tree. A span whose parent hasn't arrived yet (a remote service still exporting) becomes a root. */
function buildTree(spans: TraceSpan[]): SpanNode[] {
  const nodes = new Map(spans.map((s) => [s.span_id, { ...s, children: [] as SpanNode[], depth: 0, orphan: false }]))
  const roots: SpanNode[] = []
  for (const n of nodes.values()) {
    const parent = n.parent_id ? nodes.get(n.parent_id) : undefined
    if (parent) parent.children.push(n)
    else { n.orphan = !!n.parent_id; roots.push(n) }
  }
  const sortRec = (list: SpanNode[], depth: number) => {
    list.sort((a, b) => a.start_ms - b.start_ms)
    for (const n of list) { n.depth = depth; sortRec(n.children, depth + 1) }
  }
  sortRec(roots, 0)
  return roots
}

/** Waterfall: one row per span, indented by depth, with a bar positioned on the trace's timeline. */
export function SpanTree({ spans, selected, onSelect }: {
  spans: TraceSpan[]; selected: string | null; onSelect: (id: string) => void
}) {
  const roots = useMemo(() => buildTree(spans), [spans])
  const total = Math.max(1, ...spans.map((s) => s.start_ms + s.duration_ms))
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const toggle = (id: string) => setCollapsed((c) => {
    const n = new Set(c)
    if (n.has(id)) n.delete(id)
    else n.add(id)
    return n
  })

  const rows: SpanNode[] = []
  const walk = (list: SpanNode[]) => {
    for (const n of list) { rows.push(n); if (!collapsed.has(n.span_id)) walk(n.children) }
  }
  walk(roots)

  return (
    <div className="span-tree" role="tree" aria-label="Spans">
      <div className="span-axis" aria-hidden="true">
        <span />
        <div className="span-axis-scale"><span>0</span><span>{fmtMs(total / 2)}</span><span>{fmtMs(total)}</span></div>
        <span />
      </div>
      {rows.map((n) => {
        const left = (n.start_ms / total) * 100
        const width = Math.max(0.4, (n.duration_ms / total) * 100)
        const err = n.status === 'ERROR'
        return (
          <div key={n.span_id} role="treeitem" aria-selected={selected === n.span_id} tabIndex={0}
               aria-expanded={n.children.length ? !collapsed.has(n.span_id) : undefined}
               className={`span-row t-${n.type} ${selected === n.span_id ? 'is-selected' : ''} ${err ? 'is-error' : ''}`}
               onClick={() => onSelect(n.span_id)}
               onKeyDown={(e) => {
                 if (e.key === 'Enter') onSelect(n.span_id)
                 if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && n.children.length) toggle(n.span_id)
               }}>
            <div className="span-name" style={{ paddingLeft: n.depth * 12 }}>
              {n.children.length > 0
                ? <button type="button" className="caret-btn" aria-label={collapsed.has(n.span_id) ? 'Expand' : 'Collapse'}
                          onClick={(e) => { e.stopPropagation(); toggle(n.span_id) }}>
                    {collapsed.has(n.span_id) ? '▸' : '▾'}</button>
                : <span className="caret-btn" />}
              <span className={`span-type st-${n.type}`}>{TYPE_LABEL[n.type] ?? n.type.toLowerCase()}</span>
              <span className="span-label" title={n.name}>{n.name}</span>
              {n.orphan && <span className="muted small" title="The parent span hasn't been exported yet">(parent pending)</span>}
            </div>
            <div className="span-track" title={`starts +${fmtMs(n.start_ms)}, takes ${fmtMs(n.duration_ms)}`}>
              <div className="span-bar" style={{ left: `${left}%`, width: `${width}%` }} />
            </div>
            <div className={`span-dur ${err ? 'status-bad' : ''}`} title={err ? 'This span failed' : undefined}>
              {err && <span aria-label="error">✕ </span>}{fmtMs(n.duration_ms)}</div>
          </div>
        )
      })}
    </div>
  )
}
