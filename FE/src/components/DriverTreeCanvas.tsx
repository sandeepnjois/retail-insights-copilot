import {
  Controls, getNodesBounds, Handle, Position, ReactFlow, type Edge, type Node, type NodeProps, type ReactFlowInstance,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { toPng, toSvg } from 'html-to-image'
import { useCallback, useMemo, useRef, type MutableRefObject } from 'react'
import { useDarkMode } from '../chartTheme'
import { fmtDelta, fmtValue, layout, NODE_H, NODE_W, pct, RELATION_HELP, STATUS_LABEL, tone } from '../driverTree'
import type { DiagnosisNode } from '../types'

/*
 * The walked driver tree as a diagram (React Flow, lazy-loaded by Diagnosis.tsx and the admin tab). Top-down: the KPI
 * at the top, its drivers below. The path the walk took is drawn bold, offsetting branches in amber, influence links
 * dashed, unexplored branches faded.
 *
 * Readable first: the first view never shrinks the nodes below 85% in the chat (wide trees are panned by dragging,
 * not squeezed), and is anchored between the KPI and the main root cause. Full screen fits the whole tree and zooms
 * with the wheel. `exportRef` receives a function that saves the whole tree as PNG or SVG (html-to-image, the
 * approach React Flow documents), whatever part of it is on screen.
 */

export type TreeExporter = (format: 'png' | 'svg', name: string) => Promise<void>

type DriverData = { n: DiagnosisNode; tone: -1 | 0 | 1; selected: boolean; blueprint: boolean }
type DriverNode = Node<DriverData, 'driver'>

function DriverCard({ data }: NodeProps<DriverNode>) {
  const { n, blueprint, selected } = data
  const effect = n.relation === 'mix' || n.relation === 'rate'
  const unit = effect ? n.parent_unit : n.unit
  const share = n.share != null && n.relation !== 'influence' && n.relation !== 'root' ? n.share : null
  return (
    <div className={`dtree-node st-${n.status} tone-${data.tone} ${selected ? 'is-sel' : ''} ${n.role === 'offsetting' ? 'is-offsetting' : ''}`}
         style={{ width: NODE_W, height: NODE_H }}>
      <Handle type="target" position={Position.Top} isConnectable={false} />
      <div className="dtree-node-top">
        {n.op && <span className="dtree-op" title={RELATION_HELP[n.op] ?? ''}>{n.op}</span>}
        <span className="dtree-label" title={n.label}>{n.label}</span>
        {n.kpi && <span className="dtree-kpi">{n.kpi}</span>}
      </div>
      {blueprint ? (
        <div className="dtree-meta">
          <span>{n.unit}{n.direction === 'lower_is_better' ? ' · lower is better' : ''}</span>
          {n.relation === 'influence' && <span>expected effect {n.effect === 'negative' ? '−' : '+'}</span>}
          {!!n.segments_by?.length && <span className="clamp">by {n.segments_by.join(', ').replace(/_/g, ' ')}</span>}
        </div>
      ) : (
        <>
          <div className="dtree-values">
            {effect ? <span className="muted">effect on parent</span>
              : <><strong>{fmtValue(unit, n.value)}</strong><span className="muted"> vs {fmtValue(unit, n.baseline)}</span></>}
          </div>
          <div className="dtree-delta">
            <span className="dtree-chip">{fmtDelta(unit, effect ? n.contribution : n.delta)}</span>
            {!effect && n.pct_change != null && n.unit !== 'percent' && <span className="muted">{n.pct_change > 0 ? '+' : ''}{n.pct_change.toFixed(1)}%</span>}
            {share != null && <span className="dtree-share" title="Share of the parent's change">{share > 1 ? '>100%' : share < 0 ? 'against' : pct(share)}</span>}
            {n.relation === 'influence' && n.corr != null && <span className="dtree-share" title="Period-by-period co-movement with the parent, signed by the expected effect">r {n.corr > 0 ? '+' : ''}{n.corr.toFixed(2)}</span>}
          </div>
          {share != null && share > 0 && <div className="dtree-bar"><span style={{ width: `${Math.min(share, 1) * 100}%` }} /></div>}
          {n.hotspot && (
            <div className="dtree-hot" title={`${n.hotspot.label}: ${n.hotspot.segment} carries ${pct(n.hotspot.share)} of the movement`}>
              ◎ {n.hotspot.segment}{n.hotspot.within ? ` › ${n.hotspot.within.segment}` : ''} <span className="muted">{pct(n.hotspot.within?.share ?? n.hotspot.share)}</span>
            </div>
          )}
        </>
      )}
      {!blueprint && STATUS_LABEL[n.status] && n.status !== 'focus' && (
        <span className={`dtree-status st-${n.status}`}>{n.role === 'offsetting' && n.status === 'root_cause' ? 'Offsetting cause' : STATUS_LABEL[n.status]}</span>
      )}
      <Handle type="source" position={Position.Bottom} isConnectable={false} />
    </div>
  )
}

const nodeTypes = { driver: DriverCard }
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

export default function DriverTreeCanvas({ nodes, selected, onSelect, height, blueprint = false, large = false, focusId, exportRef }: {
  nodes: DiagnosisNode[]
  selected: string | null
  onSelect: (id: string) => void
  height: number
  blueprint?: boolean
  large?: boolean                          // full screen: fit the whole tree, wheel zoom
  focusId?: string                         // the first view is anchored between the KPI and this node
  exportRef?: MutableRefObject<TreeExporter | null>
}) {
  const dark = useDarkMode()
  const wrap = useRef<HTMLDivElement>(null)
  const { rfNodes, rfEdges, box } = useMemo(() => {
    const byId = new Map(nodes.map((n) => [n.id, n]))
    const box = layout(nodes)
    const rfNodes: DriverNode[] = nodes.map((n) => ({
      id: n.id, type: 'driver', position: box.pos.get(n.id) ?? { x: 0, y: 0 }, draggable: false, connectable: false,
      width: NODE_W, height: NODE_H,
      data: { n, tone: blueprint ? 0 : tone(n, byId), selected: selected === n.id, blueprint },
    }))
    const rfEdges: Edge[] = nodes.filter((n) => n.parent && byId.has(n.parent)).map((n) => {
      const onPath = n.status === 'driver' || n.status === 'root_cause'
      const offset = n.status === 'offset' || n.role === 'offsetting'
      const faded = !blueprint && (n.status === 'not_checked' || n.status === 'stable')
      const stroke = blueprint ? 'var(--muted)' : offset ? 'var(--amber)' : onPath ? 'var(--red)' : 'var(--line)'
      return {
        id: `${n.parent}-${n.id}`, source: n.parent!, target: n.id, type: 'smoothstep', selectable: false,
        label: n.op || undefined, labelStyle: { fill: 'var(--ink-2)', fontSize: 12, fontWeight: 650 },
        labelBgStyle: { fill: 'var(--panel)' }, labelBgPadding: [4, 2] as [number, number],
        style: { stroke, strokeWidth: onPath || offset ? 2.4 : 1.4, strokeDasharray: n.relation === 'influence' ? '5 4' : undefined,
                 opacity: faded ? 0.55 : 1 },
        animated: !blueprint && onPath,
      }
    })
    return { rfNodes, rfEdges, box }
  }, [nodes, selected, blueprint])

  const onInit = useCallback((rf: ReactFlowInstance<DriverNode, Edge>) => {
    const el = wrap.current
    if (el) {
      const pad = 24
      const cw = el.clientWidth, ch = el.clientHeight
      const fit = Math.min((cw - 2 * pad) / box.width, (ch - 2 * pad) / box.height)
      const z = large ? clamp(fit, 0.4, 1.15) : clamp(fit, 0.85, 1)
      const focus = focusId ? box.pos.get(focusId) : undefined
      const anchor = focus ? (box.rootX + focus.x + NODE_W / 2) / 2 : box.rootX
      const x = box.width * z <= cw - 2 * pad ? (cw - box.width * z) / 2
        : clamp(cw / 2 - anchor * z, cw - pad - box.width * z, pad)            // keep the tree's edges in reach
      const y = box.height * z <= ch - 2 * pad ? (ch - box.height * z) / 2 : pad
      rf.setViewport({ x, y, zoom: z })
    }
    if (exportRef) {
      exportRef.current = async (format, name) => {
        const vp = wrap.current?.querySelector<HTMLElement>('.react-flow__viewport')
        if (!vp) return
        const b = getNodesBounds(rf.getNodes())
        const pad = 32
        const w = Math.ceil(b.width + 2 * pad), h = Math.ceil(b.height + 2 * pad)
        const bg = getComputedStyle(document.documentElement).getPropertyValue('--panel').trim() || '#ffffff'
        const opts = { backgroundColor: bg, width: w, height: h, pixelRatio: 2,
                       style: { width: `${w}px`, height: `${h}px`, transform: `translate(${pad - b.x}px, ${pad - b.y}px) scale(1)` } }
        const url = format === 'png' ? await toPng(vp, opts) : await toSvg(vp, opts)
        const a = document.createElement('a')
        a.href = url
        a.download = `${name}.${format}`
        a.click()
      }
    }
  }, [box, large, focusId, exportRef])

  return (
    <div className="dtree-canvas" ref={wrap} style={{ height }}>
      <ReactFlow nodes={rfNodes} edges={rfEdges} nodeTypes={nodeTypes} colorMode={dark ? 'dark' : 'light'} onInit={onInit}
                 minZoom={0.3} maxZoom={2} nodesDraggable={false} nodesConnectable={false} elementsSelectable
                 zoomOnScroll={large} preventScrolling={large} zoomOnPinch panOnDrag zoomOnDoubleClick={false}
                 onNodeClick={(_, node) => onSelect(node.id)}>
        <Controls showInteractive={false} position="bottom-right" />
      </ReactFlow>
    </div>
  )
}
