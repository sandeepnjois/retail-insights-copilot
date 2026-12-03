import type { DiagnosisNode, DriverStatus, DriverUnit } from './types'
import { currencySymbol } from './usecase'

/*
 * Helpers for the driver-tree diagram: number formatting in each node's unit, what a node's status means, how good
 * or bad its change is, and a top-down tidy layout (the KPI at the top, its drivers below).
 */

export function fmtValue(unit: DriverUnit | undefined, v: number | null | undefined): string {
  if (v == null) return '–'
  switch (unit) {
    case 'currency': return Math.abs(v) >= 1000 ? `${currencySymbol()}${Math.round(v).toLocaleString('en-US')}` : `${currencySymbol()}${v.toFixed(2)}`
    case 'percent': return `${v.toFixed(1)}%`
    case 'count': return Math.round(v).toLocaleString('en-US')
    case 'hours': return `${Math.round(v).toLocaleString('en-US')} h`
    default: return v.toLocaleString('en-US', { maximumFractionDigits: 2 })
  }
}

export function fmtDelta(unit: DriverUnit | undefined, d: number | null | undefined): string {
  if (d == null) return '–'
  const s = d >= 0 ? '+' : '−'
  const a = Math.abs(d)
  switch (unit) {
    case 'currency': { const c = currencySymbol(); return a >= 10000 ? `${s}${c}${(a / 1000).toFixed(1)}k` : a >= 100 ? `${s}${c}${Math.round(a).toLocaleString('en-US')}` : `${s}${c}${a.toFixed(2)}` }
    case 'percent': return `${s}${a < 1 ? a.toFixed(2) : a.toFixed(1)} pts`
    case 'count': return `${s}${Math.round(a).toLocaleString('en-US')}`
    case 'hours': return `${s}${Math.round(a).toLocaleString('en-US')} h`
    default: return `${s}${a.toLocaleString('en-US', { maximumFractionDigits: 2 })}`
  }
}

export const pct = (x: number | null | undefined) => (x == null ? '–' : `${Math.round(x * 100)}%`)

export const STATUS_LABEL: Record<DriverStatus, string> = {
  focus: 'Asked about', root_cause: 'Root cause', driver: 'On the path', offset: 'Offsetting', minor: 'Small effect',
  stable: 'Stable', not_checked: 'Not checked', blueprint: '',
}
export const STATUS_HELP: Record<DriverStatus, string> = {
  focus: 'The KPI the question is about.',
  root_cause: 'The deepest driver on a path that explains the change.',
  driver: 'Explains a large share of its parent’s change, so the walk went deeper here.',
  offset: 'Moved against the change and hid part of it.',
  minor: 'Moved, but explains only a small share of its parent’s change.',
  stable: 'Did not move by more than its materiality threshold.',
  not_checked: 'Its parent did not move, so the walk did not go here.',
  blueprint: '',
}
export const RELATION_HELP: Record<string, string> = {
  '×': 'multiplies into its parent', '÷': 'divides into its parent', '+': 'adds to its parent',
  '−': 'subtracts from its parent', mix: 'mix effect of its parent', rate: 'rate effect of its parent',
  '~': 'influences its parent (evidence, not arithmetic)',
}

/** Good (+1), bad (−1) or neutral (0) for the business, from the node's direction (a mix/rate effect: its parent's). */
export function tone(n: DiagnosisNode, byId: Map<string, DiagnosisNode>): -1 | 0 | 1 {
  const isEffect = n.relation === 'mix' || n.relation === 'rate'
  const d = isEffect ? n.contribution : n.delta
  if (d == null || Math.abs(d) < 1e-9) return 0
  if (!isEffect && n.material === false) return 0
  const dir = isEffect ? byId.get(n.parent ?? '')?.direction : n.direction
  const good = dir === 'lower_is_better' ? d < 0 : d > 0
  return good ? 1 : -1
}

/** Nodes on the walked path: explored nodes and their ancestors (what "walked path only" keeps). */
export function walkedIds(nodes: DiagnosisNode[]): Set<string> {
  const keep = new Set<string>()
  const byId = new Map(nodes.map((n) => [n.id, n]))
  for (const n of nodes) {
    if (['focus', 'root_cause', 'driver', 'offset'].includes(n.status)) {
      let cur: DiagnosisNode | undefined = n
      while (cur && !keep.has(cur.id)) { keep.add(cur.id); cur = cur.parent ? byId.get(cur.parent) : undefined }
    }
  }
  return keep
}

/** The walked path plus the direct components of every walked node (so "traffic held steady" stays visible), without
 *  the branches below nodes the walk didn't go into. */
export function pathView(nodes: DiagnosisNode[]): DiagnosisNode[] {
  const walked = walkedIds(nodes)
  return nodes.filter((n) => walked.has(n.id) || (n.parent && walked.has(n.parent) && n.status !== 'not_checked'))
}

export const NODE_W = 210
export const NODE_H = 126
const GAP_X = 22
const GAP_Y = 54

/** Top-down tidy layout: depth → y, leaves side by side → x, parents centred over their children.
 *  Returns top-left positions, the canvas size and the root's centre (where the first view is anchored). */
export function layout(nodes: DiagnosisNode[]): {
  pos: Map<string, { x: number; y: number }>; width: number; height: number; rootX: number
} {
  const kids = new Map<string, DiagnosisNode[]>()
  for (const n of nodes) if (n.parent) kids.set(n.parent, [...(kids.get(n.parent) ?? []), n])
  const ids = new Set(nodes.map((n) => n.id))
  const roots = nodes.filter((n) => !n.parent || !ids.has(n.parent))
  const pos = new Map<string, { x: number; y: number }>()
  let slot = 0
  let maxDepth = 0
  const place = (n: DiagnosisNode, depth: number): number => {
    maxDepth = Math.max(maxDepth, depth)
    const cs = kids.get(n.id) ?? []
    let x: number
    if (!cs.length) { x = slot * (NODE_W + GAP_X); slot += 1 }
    else { const xs = cs.map((c) => place(c, depth + 1)); x = (xs[0] + xs[xs.length - 1]) / 2 }
    pos.set(n.id, { x, y: depth * (NODE_H + GAP_Y) })
    return x
  }
  roots.forEach((r) => place(r, 0))
  const root = roots[0] ? pos.get(roots[0].id) : undefined
  return { pos, width: Math.max(slot, 1) * (NODE_W + GAP_X) - GAP_X, height: (maxDepth + 1) * (NODE_H + GAP_Y) - GAP_Y,
           rootX: (root?.x ?? 0) + NODE_W / 2 }
}
