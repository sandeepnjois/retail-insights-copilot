import { useMemo, useState } from 'react'
import { CheckIcon, CopyIcon } from './Icons'
import { currencySymbol, uc } from '../usecase'

/*
 * Result table used by the data cards and the Sources preview.
 *   - Click a column header to sort: ascending, descending, then back to the original order.
 *     Numbers sort as numbers, text naturally ("S2" before "S10"), empty cells always last.
 *   - Filter box (results with more than FILTER_MIN rows): keeps rows where any cell contains the text.
 *   - Row count, and Copy: the visible rows as tab-separated text, so they paste into Excel / Sheets as cells.
 */

const FILTER_MIN = 8
const NUMERIC = /^-?\d+(\.\d+)?$/
// column-name parts shown in capitals: the platform's, plus the use-case pack's (ui.acronyms)
const BASE_ACRONYMS = ['id', 'kpi', 'pct', 'yoy', 'wow']
let acronyms: Set<string> | null = null
const isAcronym = (w: string) => (acronyms ??= new Set([...BASE_ACRONYMS, ...(uc.acronyms ?? [])])).has(w)

const header = (col: string) =>
  col.split('_').map((w) => (isAcronym(w) ? w.toUpperCase() : (w[0]?.toUpperCase() ?? '') + w.slice(1))).join(' ')

const isNumber = (v: unknown) => typeof v === 'number' || (typeof v === 'string' && NUMERIC.test(v))

// A column holds money when its name says so and nothing says it counts things or is a ratio.
const MONEY = /(sales|cost|value|revenue|price|plan|cogs|amount|spend|margin_dollars|dollars|usd)/
const NOT_MONEY = /(pct|percent|rate|ratio|share|units|unit|qty|quantity|count|number|num|transactions|orders|items|index|score|days|hours|weeks)/

function cellText(col: string, v: unknown): string {
  if (v == null) return ''
  if (isNumber(v)) {
    const c = col.toLowerCase()
    if (/(^|_)(id|week|year|quarter|month|period)$/.test(c)) return String(v)        // identifiers: no separators
    const n = Number(v)
    const money = MONEY.test(c) && !NOT_MONEY.test(c)
    const s = n.toLocaleString(undefined, { maximumFractionDigits: Math.abs(n) >= 100 ? 0 : 2,
                                            minimumFractionDigits: money && Math.abs(n) < 100 ? 2 : 0 })
    return money ? `${currencySymbol()}${s}` : s
  }
  return typeof v === 'object' ? JSON.stringify(v) : String(v)
}

type Sort = { col: string; dir: 'asc' | 'desc' } | null
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })

export function DataTable({ columns, rows }: { columns: string[]; rows: Record<string, unknown>[] }) {
  const [sort, setSort] = useState<Sort>(null)
  const [query, setQuery] = useState('')
  const [copied, setCopied] = useState(false)

  const numeric = useMemo(() => Object.fromEntries(columns.map((c) => [c, rows.length > 0 && rows.every((r) =>
    r[c] == null || isNumber(r[c]))])), [columns, rows])

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase()
    let out = q ? rows.filter((r) => columns.some((c) => cellText(c, r[c]).toLowerCase().includes(q)
                                                         || String(r[c] ?? '').toLowerCase().includes(q))) : rows
    if (sort) {
      const { col, dir } = sort
      const sign = dir === 'asc' ? 1 : -1
      out = [...out].sort((a, b) => {
        const x = a[col], y = b[col]
        if (x == null || x === '') return y == null || y === '' ? 0 : 1          // empty cells last
        if (y == null || y === '') return -1
        return sign * (numeric[col] ? Number(x) - Number(y) : collator.compare(String(x), String(y)))
      })
    }
    return out
  }, [rows, columns, query, sort, numeric])

  const cycle = (col: string) =>
    setSort((s) => (s?.col !== col ? { col, dir: numeric[col] ? 'desc' : 'asc' }          // numbers: biggest first
      : s.dir === (numeric[col] ? 'desc' : 'asc') ? { col, dir: numeric[col] ? 'asc' : 'desc' } : null))

  const copy = async () => {
    const tsv = (v: unknown) => (v == null ? '' : String(v).replace(/[\t\r\n]+/g, ' '))
    const text = [columns.map(header).join('\t'), ...shown.map((r) => columns.map((c) => tsv(r[c])).join('\t'))].join('\n')
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch { /* clipboard blocked: nothing to do */ }
  }

  return (
    <div className="dt">
      <div className="dt-bar">
        {rows.length > FILTER_MIN && (
          <input className="dt-filter" type="search" value={query} placeholder="Filter rows…" aria-label="Filter rows"
                 onChange={(e) => setQuery(e.target.value)} />
        )}
        <span className="dt-count muted small">
          {shown.length === rows.length ? `${rows.length} row${rows.length === 1 ? '' : 's'}` : `${shown.length} of ${rows.length} rows`}
          {sort && <> · sorted by {header(sort.col)} {sort.dir === 'asc' ? '↑' : '↓'}
            <button type="button" className="link-btn" onClick={() => setSort(null)}>reset</button></>}
        </span>
        <button type="button" className={`icon-btn ${copied ? 'is-copied' : ''}`} onClick={copy}
                title={copied ? 'Copied!' : 'Copy rows (paste into Excel or Sheets)'}
                aria-label={copied ? 'Copied to clipboard' : 'Copy rows'}>
          {copied ? <CheckIcon size={14} /> : <CopyIcon size={14} />}
        </button>
      </div>
      <div className="table-wrap preview">
        <table>
          <thead>
            <tr>
              {columns.map((c) => {
                const dir = sort?.col === c ? sort.dir : null
                return (
                  <th key={c} className={numeric[c] ? 'num' : ''}
                      aria-sort={dir === 'asc' ? 'ascending' : dir === 'desc' ? 'descending' : 'none'}>
                    <button type="button" className={`th-sort ${dir ? 'is-sorted' : ''}`} onClick={() => cycle(c)}
                            title={`Sort by ${header(c)}`}>
                      <span>{header(c)}</span>
                      <span className="sort-ind" aria-hidden="true">{dir === 'asc' ? '▲' : dir === 'desc' ? '▼' : '↕'}</span>
                    </button>
                  </th>
                )
              })}
            </tr>
          </thead>
          <tbody>
            {shown.map((r, j) => (
              <tr key={j}>{columns.map((c) => <td key={c} className={numeric[c] ? 'num' : ''}>{cellText(c, r[c])}</td>)}</tr>
            ))}
            {!shown.length && <tr><td colSpan={columns.length} className="muted small">No rows match “{query}”.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  )
}
