import { useEffect, useRef, useState } from 'react'
import { downloadCsv, slug } from '../csv'
import type { CitationBlock } from '../types'
import { AGENT_NAMES } from './AgentActivity'
import { DataTable } from './DataTable'
import { DownloadIcon, TableIcon } from './Icons'
import { SqlBlock } from './Sql'

/** Where the answer came from: tenant tables / governed KPIs (D#), SOP sections (S#) and the user's files (U#). */
export function Sources({ citations, open, setOpen, highlight }: {
  citations: CitationBlock[]
  open: boolean
  setOpen: (v: boolean) => void
  highlight: string | null
}) {
  const refs = useRef<Record<string, HTMLLIElement | null>>({})
  const [preview, setPreview] = useState<string | null>(null)
  const [showAll, setShowAll] = useState(false)
  useEffect(() => {
    if (open && highlight) refs.current[highlight]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [open, highlight])
  if (!citations.length) return null

  const cited = citations.filter((c) => c.cited !== false)
  const shown = cited.length ? cited : citations
  const others = citations.filter((c) => !shown.includes(c))
  const tables = [...new Set(shown.filter((c) => c.kind !== 'doc_sql').flatMap((c) => c.tables ?? []))]
  const sops = [...new Set(shown.map((c) => c.sop_id ?? c.source).filter(Boolean))]
  const files = [...new Set(shown.flatMap((c) => (c.kind === 'doc' ? [c.filename] : c.kind === 'doc_sql' ? c.files ?? [] : [])))]
  const verified = shown.filter((c) => c.verified).length

  return (
    <div className="sources">
      <button type="button" className="sources-head" onClick={() => setOpen(!open)}>
        <span className="sources-title">Sources</span>
        {tables.length > 0 && <span className="pill pill-data">{tables.length} table{tables.length > 1 ? 's' : ''}</span>}
        {sops.length > 0 && <span className="pill pill-sop">{sops.join(', ')}</span>}
        {files.length > 0 && <span className="pill pill-doc" title={files.join(', ')}>{files.length} file{files.length > 1 ? 's' : ''}</span>}
        {verified > 0 && <span className="pill pill-verified" title="Answered with known-good SQL approved by your organisation">✓ verified{verified > 1 ? ` ×${verified}` : ''}</span>}
        <span className="chev">{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <ul className="source-list">
          {(showAll ? [...shown, ...others] : shown).map((c, i) => {
            const id = c.id ?? `${c.source}-${i}`
            const isSop = c.kind === 'sop' || !!c.source
            const isDoc = c.kind === 'doc'
            return (
              <li key={id} ref={(el) => { refs.current[id] = el }}
                  className={`source ${isSop ? 'source-sop' : isDoc || c.kind === 'doc_sql' ? 'source-doc' : 'source-data'} ${highlight === id ? 'is-hl' : ''} ${c.cited === false ? 'is-uncited' : ''}`}>
                <div className="source-top">
                  {c.id && <span className={`cite cite-${c.id[0]}`}>{c.id}</span>}
                  <span className="source-title">{(c.title ?? `${c.source} Section ${c.section}`).replace(/§\s?/g, 'Section ')}</span>
                  {c.agent && <span className="muted small">via {AGENT_NAMES[c.agent] ?? c.agent}</span>}
                  {c.verified && <span className="pill pill-verified" title={`Verified query “${c.verified.name}” (v${c.verified.version}): known-good SQL approved by your organisation, not written for this answer.`}>✓ verified</span>}
                  {c.reused && <span className="pill pill-reused" title="This answer reused a source from earlier in the conversation; no new query was run.">earlier in this chat</span>}
                </div>
                {isDoc ? (
                  <>
                    <div className="muted small">Your file · {c.location}</div>
                    {c.excerpt && <blockquote>{c.excerpt}</blockquote>}
                  </>
                ) : isSop ? (
                  <>
                    {c.heading_path && <div className="muted small">{c.heading_path}{c.version ? ` · v${c.version}` : ''}</div>}
                    {(c.excerpt || c.quote) && <blockquote>{c.excerpt ?? c.quote}</blockquote>}
                  </>
                ) : (
                  <>
                    <div className="tables">
                      {c.kind === 'doc_sql' && <span className="muted small">from {(c.files ?? []).join(', ')}:</span>}
                      {(c.tables ?? []).map((t) => <code key={t}>{t}</code>)}
                      {c.row_count != null && <span className="muted small">{c.row_count} rows</span>}
                      {c.scope?.length ? <span className="muted small">scope {c.scope.join(', ')}</span> : null}
                    </div>
                    {c.sql && <details><summary>{c.kind === 'kpi' ? 'Governed KPI SQL' : c.verified ? `Verified query SQL · ${c.verified.name}` : c.kind === 'doc_sql' ? 'Generated SQL (DuckDB, over your file)' : 'Generated SQL'}</summary><SqlBlock sql={c.sql} /></details>}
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
                    {preview === id && c.result && <DataTable columns={c.result.columns} rows={c.result.rows} />}
                  </>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {open && others.length > 0 && (
        <button type="button" className="link-btn sources-more" onClick={() => setShowAll(!showAll)}>
          {showAll ? 'Hide the other sources'
            : `Show ${others.length} more source${others.length === 1 ? '' : 's'} the agents checked but the answer doesn't cite`}
        </button>
      )}
    </div>
  )
}
