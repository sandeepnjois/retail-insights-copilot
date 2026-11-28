import { useEffect, useRef, useState } from 'react'
import { downloadCsv, slug } from '../csv'
import type { CitationBlock } from '../types'
import { AGENT_NAMES } from './AgentActivity'
import { DownloadIcon, TableIcon } from './Icons'

/** Where the answer came from: tenant tables / governed KPIs (D#) and SOP sections (S#). */
export function Sources({ citations, open, setOpen, highlight }: {
  citations: CitationBlock[]
  open: boolean
  setOpen: (v: boolean) => void
  highlight: string | null
}) {
  const refs = useRef<Record<string, HTMLLIElement | null>>({})
  const [preview, setPreview] = useState<string | null>(null)
  useEffect(() => {
    if (open && highlight) refs.current[highlight]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [open, highlight])
  if (!citations.length) return null

  const cited = citations.filter((c) => c.cited !== false)
  const shown = cited.length ? cited : citations
  const tables = [...new Set(shown.flatMap((c) => c.tables ?? []))]
  const sops = [...new Set(shown.map((c) => c.sop_id ?? c.source).filter(Boolean))]

  return (
    <div className="sources">
      <button type="button" className="sources-head" onClick={() => setOpen(!open)}>
        <span className="sources-title">Sources</span>
        {tables.length > 0 && <span className="pill pill-data">{tables.length} table{tables.length > 1 ? 's' : ''}</span>}
        {sops.length > 0 && <span className="pill pill-sop">{sops.join(', ')}</span>}
        <span className="chev">{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <ul className="source-list">
          {citations.map((c, i) => {
            const id = c.id ?? `${c.source}-${i}`
            const isSop = c.kind === 'sop' || !!c.source
            return (
              <li key={id} ref={(el) => { refs.current[id] = el }}
                  className={`source ${isSop ? 'source-sop' : 'source-data'} ${highlight === id ? 'is-hl' : ''} ${c.cited === false ? 'is-uncited' : ''}`}>
                <div className="source-top">
                  {c.id && <span className={`cite cite-${c.id[0]}`}>{c.id}</span>}
                  <span className="source-title">{(c.title ?? `${c.source} Section ${c.section}`).replace(/§\s?/g, 'Section ')}</span>
                  {c.agent && <span className="muted small">via {AGENT_NAMES[c.agent] ?? c.agent}</span>}
                </div>
                {isSop ? (
                  <>
                    {c.heading_path && <div className="muted small">{c.heading_path}{c.version ? ` · v${c.version}` : ''}</div>}
                    {(c.excerpt || c.quote) && <blockquote>{c.excerpt ?? c.quote}</blockquote>}
                  </>
                ) : (
                  <>
                    <div className="tables">
                      {(c.tables ?? []).map((t) => <code key={t}>{t}</code>)}
                      {c.row_count != null && <span className="muted small">{c.row_count} rows</span>}
                      {c.scope?.length ? <span className="muted small">scope {c.scope.join(', ')}</span> : null}
                    </div>
                    {c.sql && <details><summary>{c.kind === 'kpi' ? 'Governed KPI SQL' : 'Generated SQL'}</summary><pre>{c.sql}</pre></details>}
                    {c.result && (
                      <div className="source-actions">
                        <button type="button" className={preview === id ? 'on' : ''}
                                onClick={() => setPreview(preview === id ? null : id)}>
                          <TableIcon size={13} />
                          {preview === id ? 'Hide table' : `View table · ${c.result.rows.length}${c.result.truncated ? '+' : ''} rows`}
                        </button>
                        {preview === id && (
                          <button type="button" title="Download CSV" aria-label="Download CSV"
                                  onClick={() => downloadCsv(`${c.id}-${slug(c.title ?? 'data')}.csv`, c.result!.columns, c.result!.rows)}>
                            <DownloadIcon size={13} />CSV
                          </button>
                        )}
                      </div>
                    )}
                    {preview === id && c.result && (
                      <div className="table-wrap preview">
                        <table>
                          <thead><tr>{c.result.columns.map((k) => <th key={k}>{k}</th>)}</tr></thead>
                          <tbody>
                            {c.result.rows.slice(0, 25).map((r, i) => (
                              <tr key={i}>{c.result!.columns.map((k) => <td key={k}>{r[k] == null ? '' : String(r[k])}</td>)}</tr>
                            ))}
                          </tbody>
                        </table>
                        {c.result.rows.length > 25 && <div className="muted small pad">Showing 25 of {c.result.rows.length} rows; download the CSV for all.</div>}
                      </div>
                    )}
                  </>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
