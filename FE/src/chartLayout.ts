/*
 * Fits a Vega-Lite spec to the space it is drawn in, before it is rendered. The Visualization Designer writes
 * the chart; presentation (sizing, axis labels) is ours, so every chart type gets the same treatment:
 *
 *   - Size. A single view fills its container (`width: "container"`), whatever width the model wrote.
 *     Multi-panel charts (hconcat / concat / facet / repeat) get panel widths that add up to the container;
 *     side-by-side panels that would be narrower than MIN_PANEL are stacked or wrapped into fewer columns.
 *   - Category axes never drop a label. Vega's overlap removal hides labels that collide, so "Seattle Downtown
 *     Flagship" can vanish next to its bar. Labels are measured with the chart font against the real band and
 *     laid out in the first way that fits:
 *       x axis: one line → wrapped onto up to 3 lines → angled → (only when even angled text can't fit) thinned
 *       y axis: one line → wrapped onto 2 lines → truncated with an ellipsis; the chart grows taller when there
 *               are more categories than its height can hold.
 *   - Legends wrap into as many columns as fit instead of running off the side in one row.
 *   - Ordered axes (quantitative, temporal, timeUnit / binned fields) keep Vega's thinning: the sequence makes
 *     a skipped tick obvious.
 *
 * Pure: takes the spec, the rows and a text measurer; returns a new spec. Runs again when the width changes.
 */

type Json = Record<string, unknown>
type Rows = Record<string, unknown>[]
export type Measure = (text: string) => number

export interface LayoutOpts {
  width: number              // container width in px
  height?: number            // forced plot height for a single view (full screen)
  fontSize: number           // axis label font size
  measure: Measure
}

const LINE = 1.25            // label line height, in font sizes
const MAX_X_LINES = 3
const MAX_Y_LINES = 2
const ANGLE = -40
const AXIS = 70              // allowance for a y axis (labels + title) beside a single view's plot
const PANEL_AXIS = 90        // the same for panels of a multi-panel chart (Vega-Lite can't "fit" those exactly)
const GAP = 20               // Vega-Lite's default spacing between panels
const MIN_PANEL = 180        // narrowest useful panel
const DISCRETE = new Set(['nominal', 'ordinal'])
const LEGEND_CHANNELS = ['color', 'fill', 'stroke', 'shape', 'strokeDash'] as const
const LEGEND_FONT = 12 / 11.5          // legend labels are 12px where axis labels are 11.5px (chartTheme)

const isObj = (v: unknown): v is Json => !!v && typeof v === 'object' && !Array.isArray(v)
const isComposite = (n: Json) => ['facet', 'repeat', 'concat', 'hconcat', 'vconcat'].some((k) => k in n)

// -- sizing ---------------------------------------------------------------------------------------------------

/** Panels per row for `n` panels in `outer` px. */
const columnsFor = (n: number, outer: number) => Math.max(1, Math.min(n, Math.floor((outer + GAP) / (MIN_PANEL + PANEL_AXIS + GAP))))
/** Plot width of each of `cols` panels side by side in `outer` px. */
const panelWidth = (cols: number, outer: number) => Math.max(MIN_PANEL, Math.floor((outer - cols * PANEL_AXIS - (cols - 1) * GAP) / cols))

/** Set plot widths on every view inside `node`, which has `outer` px. */
function size(node: Json, outer: number, datasets: Record<string, Rows>) {
  if (Array.isArray(node.hconcat)) {
    const kids = node.hconcat.filter(isObj)
    if (columnsFor(kids.length, outer) < kids.length) {              // too narrow side by side: stack them
      node.vconcat = node.hconcat
      delete node.hconcat
      for (const k of kids) size(k, outer, datasets)
    } else {
      const w = panelWidth(kids.length, outer)
      for (const k of kids) size(k, w + PANEL_AXIS, datasets)
    }
  } else if (Array.isArray(node.vconcat)) {
    for (const k of node.vconcat.filter(isObj)) size(k, outer, datasets)
  } else if (Array.isArray(node.concat)) {
    const kids = node.concat.filter(isObj)
    const cols = Math.min(columnsFor(kids.length, outer), typeof node.columns === 'number' ? node.columns : Infinity)
    node.columns = cols
    for (const k of kids) size(k, panelWidth(cols, outer) + PANEL_AXIS, datasets)
  } else if (isObj(node.facet) && isObj(node.spec)) {
    const f = node.facet
    const colField = isObj(f.column) ? f.column.field : typeof f.field === 'string' ? f.field : undefined
    const n = typeof colField === 'string' ? (distinct(colField, datasets)?.length ?? 1) : 1
    let cols = Math.min(columnsFor(n, outer), typeof node.columns === 'number' ? node.columns : Infinity)
    if (isObj(f.column) && !f.row && cols < n) node.facet = { ...f.column }  // column facet too wide: wrap it
    if (isObj(f.column) && cols >= n) cols = n
    if (!isObj(f.column) || cols < n) node.columns = cols
    // A facet draws one shared y axis per row, so panels get a little more than in a concat.
    node.spec.width = Math.max(MIN_PANEL, Math.floor((outer - PANEL_AXIS - (cols - 1) * GAP) / cols))
    stripSize(node.spec)
  } else if (node.repeat !== undefined && isObj(node.spec)) {
    const r = node.repeat
    const n = Array.isArray(r) ? r.length : isObj(r) && Array.isArray(r.column) ? r.column.length : 1
    const cols = Array.isArray(r) ? columnsFor(n, outer) : n
    if (Array.isArray(r)) node.columns = cols
    node.spec.width = panelWidth(cols, outer)
    stripSize(node.spec)
  } else {                                                          // a view (mark or layer)
    const axis = hasCategoryY(node) ? yLabelLimit(outer) + 34 : PANEL_AXIS
    node.width = Math.max(MIN_PANEL, outer - axis)
    stripSize(node)
  }
}

/** Label room for a category y axis in a view `outer` px wide (labels beyond it end in "…"). */
const yLabelLimit = (outer: number) => Math.round(Math.min(220, Math.max(90, outer * 0.3)))

function hasCategoryY(view: Json): boolean {
  const encs = [view.encoding, ...(Array.isArray(view.layer) ? view.layer.map((l) => (isObj(l) ? l.encoding : undefined)) : [])]
  return encs.some((e) => isObj(e) && isObj(e.y) && DISCRETE.has(e.y.type as string))
}

/** Layers take their parent's size. */
function stripSize(view: Json) {
  if (Array.isArray(view.layer)) for (const l of view.layer) if (isObj(l)) { delete l.width; delete l.height }
}

// -- labels ---------------------------------------------------------------------------------------------------

/** Every view with an `encoding` (unit specs, layers, nested views), the encoding it inherits and its plot width. */
function* views(node: unknown, inherited: Json = {}, width = 0): Generator<{ enc: Json; inherited: Json; width: number }> {
  if (!isObj(node)) return
  const w = typeof node.width === 'number' ? node.width : width
  const enc = isObj(node.encoding) ? node.encoding : undefined
  if (enc) yield { enc, inherited, width: w }
  const scope = enc ? { ...inherited, ...enc } : inherited
  for (const key of ['layer', 'hconcat', 'vconcat', 'concat']) {
    const kids = node[key]
    if (Array.isArray(kids)) for (const k of kids) yield* views(k, scope, w)
  }
  if (isObj(node.spec)) yield* views(node.spec, scope, w)            // facet / repeat
}

/** Greedy word wrap to `max` px; words longer than a line stay whole (Vega truncates them at labelLimit). */
export function wrap(text: string, max: number, measure: Measure): string[] {
  const lines: string[] = []
  let cur = ''
  for (const w of text.split(/\s+/).filter(Boolean)) {
    const next = cur ? `${cur} ${w}` : w
    if (!cur || measure(next) <= max) cur = next
    else { lines.push(cur); cur = w }
  }
  if (cur) lines.push(cur)
  return lines.length ? lines : [text]
}

/** labelExpr that swaps the labels needing it for their wrapped lines (Vega draws an array as lines). */
function wrapExpr(wrapped: Map<string, string[]>): string | undefined {
  const entries = [...wrapped].filter(([, lines]) => lines.length > 1)
  if (!entries.length) return undefined
  const table = entries.map(([k, v]) => `${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(', ')
  return `{${table}}[datum.label] || datum.label`
}

function channel(enc: Json, inherited: Json, ch: string): { field?: string; type?: string; def?: Json } {
  const own = isObj(enc[ch]) ? enc[ch] : undefined
  const up = isObj(inherited[ch]) ? inherited[ch] : undefined
  const field = (own?.field ?? up?.field) as string | undefined
  const sameField = up && up.field === field
  const type = (own?.type ?? (sameField ? up?.type : undefined)) as string | undefined
  const ordered = !!(own?.timeUnit ?? own?.bin ?? (sameField ? (up?.timeUnit ?? up?.bin) : undefined))
  return { field, type: ordered ? 'temporal' : type, def: own }
}

/** Values of fields made by `fold` transforms: the folded field names (e.g. a "measure" colour key). */
function foldedValues(spec: Json): Map<string, string[]> {
  const out = new Map<string, string[]>()
  const walk = (n: unknown) => {
    if (Array.isArray(n)) n.forEach(walk)
    else if (isObj(n)) {
      if (Array.isArray(n.fold)) {
        const key = Array.isArray(n.as) && typeof n.as[0] === 'string' ? n.as[0] : 'key'
        out.set(key, n.fold.map(String))
      }
      Object.values(n).forEach(walk)
    }
  }
  walk(spec)
  return out
}

function distinct(field: string, datasets: Record<string, Rows>): string[] | null {
  const seen = new Set<string>()
  let found = false
  for (const rows of Object.values(datasets)) {
    for (const r of rows) {
      if (field in r) { found = true; if (r[field] != null) seen.add(String(r[field])) }
    }
  }
  return found ? [...seen] : null       // null: a field made by a transform; its values aren't known here
}

/** Texts the axis will show. When the model maps values to labels itself (labelExpr), the quoted strings in
 *  its expression are what gets drawn, so those are measured too. */
function shownLabels(values: string[], def: Json): { labels: string[]; ownExpr: boolean } {
  const expr = isObj(def.axis) && typeof def.axis.labelExpr === 'string' ? def.axis.labelExpr : ''
  if (!expr) return { labels: values, ownExpr: false }
  const literals = [...expr.matchAll(/'([^']*)'|"([^"]*)"/g)].map((m) => m[1] ?? m[2]).filter((t) => t && t.length > 1)
  return { labels: [...values, ...literals], ownExpr: true }
}

interface AxisPlan { axis: Json; height?: number }

function planX(labels: string[], band: number, canWrap: boolean, o: LayoutOpts): AxisPlan {
  const avail = Math.max(24, band - 6)
  const lineH = o.fontSize * LINE
  const widest = Math.max(0, ...labels.map(o.measure))
  if (widest <= avail) {     // a little slack over the measured width: the browser's text metrics vary slightly
    return { axis: { labelAngle: 0, labelOverlap: false, labelLimit: Math.ceil(Math.max(avail, widest + 8)) } }
  }
  if (canWrap) {
    const wrapped = new Map(labels.map((l) => [l, wrap(l, avail, o.measure)]))
    const lines = Math.max(...[...wrapped.values()].map((w) => w.length))
    const longestWord = Math.max(...labels.flatMap((l) => l.split(/\s+/)).map(o.measure))
    if (lines <= MAX_X_LINES && longestWord <= avail * 1.15) {
      return { axis: { labelAngle: 0, labelOverlap: false, labelLimit: Math.ceil(avail), labelLineHeight: lineH,
                       labelExpr: wrapExpr(wrapped) } }
    }
  }
  // Angled: neighbouring labels sit one band apart, so they clear each other while that gap, measured across
  // the slant, is taller than a line of text.
  const fits = band * Math.sin((Math.abs(ANGLE) * Math.PI) / 180) >= lineH * 0.95
  return { axis: { labelAngle: ANGLE, labelLimit: 150, labelOverlap: fits ? false : 'parity' } }
}

function planY(labels: string[], plotH: number, width: number, canWrap: boolean, o: LayoutOpts): AxisPlan {
  const lineH = o.fontSize * LINE
  const minBand = lineH + 5
  const height = plotH / labels.length < minBand ? Math.ceil(labels.length * minBand) : undefined
  const band = (height ?? plotH) / labels.length
  const limit = yLabelLimit(width)
  if (Math.max(0, ...labels.map(o.measure)) <= limit) return { axis: { labelOverlap: false, labelLimit: limit }, height }
  if (canWrap && band >= lineH * MAX_Y_LINES + 4) {
    const wrapped = new Map(labels.map((l) => [l, wrap(l, limit, o.measure)]))
    if ([...wrapped.values()].every((w) => w.length <= MAX_Y_LINES)) {
      return { axis: { labelOverlap: false, labelLimit: limit, labelLineHeight: lineH, labelExpr: wrapExpr(wrapped) }, height }
    }
  }
  return { axis: { labelOverlap: false, labelLimit: limit }, height }      // long names end in "…"; tooltips have them
}

/** Top legends are one row by default; wrap them into as many columns as fit, so they never widen the chart. */
function planLegend(labels: string[], title: string, width: number, o: LayoutOpts): Json {
  const m = (t: string) => o.measure(t) * LEGEND_FONT
  const titleW = title ? m(title) + 14 : 0
  const avail = Math.max(120, width - titleW)
  const labelLimit = Math.max(60, Math.min(220, avail - 30))
  const entry = Math.min(labelLimit, Math.max(0, ...labels.map(m))) + 30       // symbol + gap + label + padding
  const columns = Math.max(1, Math.min(labels.length, Math.floor(avail / entry)))
  return { columns, labelLimit }
}

/** Merge our label layout into the channel's axis, keeping the model's format / title / labelExpr. */
function applyAxis(def: Json, plan: Json) {
  if (def.axis === null) return
  const axis = { ...(isObj(def.axis) ? def.axis : {}), ...plan }
  if (axis.labelExpr === undefined) delete axis.labelExpr
  def.axis = axis
}

export function layoutSpec(spec: Json, datasets: Record<string, Rows>, o: LayoutOpts): Json {
  const s = structuredClone(spec) as Json
  const single = !isComposite(s)
  if (single) {
    s.width = 'container'
    if (o.height) s.height = o.height
    stripSize(s)
    s.autosize = { type: 'fit', contains: 'padding', resize: true }
  } else {
    size(s, o.width, datasets)
    s.autosize = { type: 'pad' }                 // "fit" only works for single and layered views
  }
  const plotH = typeof s.height === 'number' ? s.height : 260
  const folded = foldedValues(s)
  const valuesOf = (field: string) => distinct(field, datasets) ?? folded.get(field) ?? null
  let grownHeight = 0

  for (const { enc, inherited, width } of views(s)) {
    const plotW = single ? Math.max(120, o.width - AXIS) : width || MIN_PANEL
    for (const ch of ['x', 'y'] as const) {
      const { field, type, def } = channel(enc, inherited, ch)
      if (!def || def.axis === null || !field || !type || !DISCRETE.has(type)) continue
      const values = valuesOf(field)
      if (!values?.length) continue          // values made by a transform: keep the theme's defaults
      const { labels, ownExpr } = shownLabels(values, def)
      if (ch === 'x') {
        applyAxis(def, planX(labels, plotW / values.length, !ownExpr, o).axis)
      } else {
        const plan = planY(labels, plotH, plotW + AXIS, !ownExpr, o)
        applyAxis(def, plan.axis)
        if (plan.height) grownHeight = Math.max(grownHeight, plan.height)
      }
    }
    for (const ch of LEGEND_CHANNELS) {
      const { field, type, def } = channel(enc, inherited, ch)
      if (!def || def.legend === null || !field || (type && !DISCRETE.has(type))) continue
      // Values unknown (made by a transform): plan for labels as wide as the label limit.
      const values = valuesOf(field) ?? ['\u2014'.repeat(40)]
      const legend = isObj(def.legend) ? def.legend : {}
      const title = typeof legend.title === 'string' ? legend.title : typeof def.title === 'string' ? def.title : field
      def.legend = { ...planLegend(values, title, single ? o.width : plotW + PANEL_AXIS, o), ...legend }
    }
  }
  if (single && grownHeight > plotH) s.height = grownHeight
  return s
}

/** Text measurer using the chart font (canvas); falls back to an average glyph width without a DOM. */
export function textMeasure(font: string, size: number): Measure {
  const ctx = typeof document !== 'undefined' ? document.createElement('canvas').getContext('2d') : null
  if (!ctx) return (t) => t.length * size * 0.56
  ctx.font = `${size}px ${font}`
  const cache = new Map<string, number>()
  return (t) => {
    let w = cache.get(t)
    if (w === undefined) { w = ctx.measureText(t).width; cache.set(t, w) }
    return w
  }
}
