import { useEffect, useRef, useState } from 'react'
import { downloadCsv, slug } from '../csv'
import type { CitationBlock } from '../types'
import { useAgentNames } from '../agents'
import { DataTable } from './DataTable'
import { DocIcon, DownloadIcon, TableIcon } from './Icons'
import { plural, sourcePath, sourceTitle } from '../text'
import { useDocViewer } from '../docViewer'
import { SqlBlock } from './Sql'
import { useSettings } from '../settings'
import { uc } from '../usecase'
import { docIdOf, isKnowledge } from '../knowledge'

/** Where the answer came from: tenant tables / governed KPIs (D#), knowledge sections (S#), the user's files (U#) and model estimates (M#). */
export function Sources({ citations, open, setOpen, highlight }: {
  citations: CitationBlock[]
  open: boolean
  setOpen: (v: boolean) => void
  highlight: string | null
}) {
  const agentName = useAgentNames()
  const refs = useRef<Record<string, HTMLLIElement | null>>({})
  const [preview, setPreview] = useState<string | null>(null)
  const [showAll, setShowAll] = useState(false)
  const { show_sql: showSql } = useSettings()          // Settings > Answers > show the queries
  const openDoc = useDocViewer()                       // in a chat: open a cited document in the side viewer
  useEffect(() => {
    if (open && highlight) refs.current[highlight]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [open, highlight])
  if (!citations.length) return null

  const cited = citations.filter((c) => c.cited !== false)
  const shown = cited.length ? cited : citations
  const others = citations.filter((c) => !shown.includes(c))
  const tables = [...new Set(shown.filter((c) => c.kind !== 'doc_sql').flatMap((c) => c.tables ?? []))]
  const docs = [...new Set(shown.filter(isKnowledge).map(docIdOf).filter(Boolean))]
  const docTitles = Object.fromEntries(shown.filter((c) => c.doc_id && c.doc_title).map((c) => [c.doc_id!, c.doc_title!]))
  const files = [...new Set(shown.flatMap((c) => (c.kind === 'doc' ? [c.filename] : c.kind === 'doc_sql' ? c.files ?? [] : [])))]
  const verified = shown.filter((c) => c.verified).length
  const models = [...new Set(shown.filter((c) => c.kind === 'model').map((c) => c.model_name ?? c.model_key ?? 'model'))]
  const trees = shown.filter((c) => c.kind === 'diagnosis').length

  const resultActions = (c: CitationBlock, id: string) => c.result && (
    <>
      <div className="source-actions">
        <button type="button" className={preview === id ? 'on' : ''}
                onClick={() => setPreview(preview === id ? null : id)}>
          <TableIcon size={13} />
          {preview === id ? 'Hide table' : c.result.truncated ? `View table · ${c.result.rows.length.toLocaleString()}+ rows`
            : `View table · ${plural(c.result.rows.length, 'row')}`}
        </button>
        {preview === id && (
          <button type="button" title="Download CSV" aria-label="Download CSV"
                  onClick={() => downloadCsv(`${c.id}-${slug(c.title ?? 'data')}.csv`, c.result!.columns, c.result!.rows)}>
            <DownloadIcon size={13} />CSV
          </button>
        )}
      </div>
      {preview === id && <DataTable columns={c.result.columns} rows={c.result.rows} />}
    </>
  )

  return (
    <div className="sources">
      <button type="button" className="sources-head" onClick={() => setOpen(!open)}>
        <span className="sources-title">Sources</span>
        {tables.length > 0 && <span className="pill pill-data">{tables.length} table{tables.length > 1 ? 's' : ''}</span>}
        {docs.length > 0 && <span className="pill pill-kb" title={docs.join(', ')}>{docs.map((s) => docTitles[s!] ?? s).join(', ')}</span>}
        {files.length > 0 && <span className="pill pill-doc" title={files.join(', ')}>{files.length} file{files.length > 1 ? 's' : ''}</span>}
        {models.length > 0 && <span className="pill pill-model" title={`Estimates from ${models.join(', ')}: predictions, not actuals`}>{models.length === 1 ? 'model estimate' : `${models.length} models`}</span>}
        {trees > 0 && <span className="pill pill-data" title="Explained by walking the organisation's KPI driver tree">driver tree</span>}
        {verified > 0 && <span className="pill pill-verified" title="Answered with known-good SQL approved by your organisation">✓ verified{verified > 1 ? ` ×${verified}` : ''}</span>}
        <span className="chev">{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <ul className="source-list">
          {(showAll ? [...shown, ...others] : shown).map((c, i) => {
            const id = c.id ?? `${c.source}-${i}`
            const isKb = isKnowledge(c)
            const isDoc = c.kind === 'doc'
            const isModel = c.kind === 'model'
            return (
              <li key={id} ref={(el) => { refs.current[id] = el }}
                  className={`source ${isModel ? 'source-model' : isKb ? 'source-kb' : isDoc || c.kind === 'doc_sql' ? 'source-doc' : 'source-data'} ${highlight === id ? 'is-hl' : ''} ${c.cited === false ? 'is-uncited' : ''}`}>
                <div className="source-top">
                  {c.id && <span className={`cite cite-${c.id[0]}`}>{c.id}</span>}
                  <span className="source-title" title={c.doc_id ? c.title : undefined}>{sourceTitle(c)}</span>
                  {c.agent && <span className="muted small">via {agentName(c.agent)}</span>}
                  {c.verified && <span className="pill pill-verified" title={`Verified query “${c.verified.name}” (v${c.verified.version}): known-good SQL approved by your organisation, not written for this answer.`}>✓ verified</span>}
                  {c.reused && <span className="pill pill-reused" title="This answer reused a source from earlier in the conversation; no new query was run.">earlier in this chat</span>}
                </div>
                {isModel ? (
                  <>
                    <div className="model-meta muted small">
                      <span className="estimate-badge">Model estimate</span>
                      <span>{c.model_name}{c.model_version ? ` v${c.model_version}` : ''} · not actuals
                        {c.interval ? ` · ranges are ${Math.round(c.interval * 100)}% intervals` : ''}
                        {c.scope?.length ? ` · ${uc.words.units} ${c.scope.join(', ')}` : ''}</span>
                    </div>
                    {!!c.warnings?.length && <ul className="model-warn">{c.warnings.map((w) => <li key={w}>⚠ {w}</li>)}</ul>}
                    {c.inputs && (
                      <div className="model-inputs" aria-label="Inputs the model ran with">
                        {Object.entries(c.inputs).map(([k, v]) => (
                          <code key={k}>{k} = {Array.isArray(v) ? v.join(', ') : String(v)}</code>))}
                      </div>
                    )}
                    {!!c.assumptions?.length && (
                      <details><summary>Assumptions</summary>
                        <ul className="model-notes">{c.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
                      </details>
                    )}
                    {resultActions(c, id)}
                  </>
                ) : isDoc ? (
                  <>
                    <div className="muted small">Your file · {c.location}</div>
                    {c.excerpt && <blockquote>{c.excerpt}</blockquote>}
                  </>
                ) : isKb ? (
                  <>
                    {c.heading_path && <div className="muted small">{sourcePath(c)}{c.version ? ` · v${c.version}` : ''}</div>}
                    {(c.excerpt || c.quote) && <blockquote>{c.excerpt ?? c.quote}</blockquote>}
                    {openDoc && c.doc_id && (
                      <div className="source-actions">
                        <button type="button" onClick={() => openDoc(c.doc_id!, c.section ?? null)}
                                title="Read the whole document, with this passage highlighted">
                          <DocIcon size={13} />View full document
                        </button>
                      </div>
                    )}
                  </>
                ) : c.kind === 'kpi_catalog' ? (
                  <dl className="kpi-defs">
                    {(c.kpis ?? []).map((k) => (
                      <div key={k.name} className="kpi-def">
                        <dt>{k.name}</dt>
                        {k.description && <dd>{k.description}</dd>}
                        {k.formula && <dd><code className="formula">{k.formula}</code></dd>}
                        {k.targets && <dd className="muted small">Target: {k.targets}</dd>}
                      </div>
                    ))}
                  </dl>
                ) : (
                  <>
                    <div className="tables">
                      {c.kind === 'doc_sql' && <span className="muted small">from {(c.files ?? []).join(', ')}:</span>}
                      {(c.tables ?? []).map((t) => <code key={t}>{t}</code>)}
                      {c.row_count != null && <span className="muted small">{plural(c.row_count, 'row')}</span>}
                      {c.scope?.length ? <span className="muted small">scope {c.scope.join(', ')}</span> : null}
                    </div>
                    {c.sql && <details open={showSql}><summary>{c.kind === 'diagnosis' ? `Driver-tree queries · governed, ${c.queries?.length ?? 1} run (first shown)` : c.kind === 'driver_segments' ? 'Driver-tree query · governed' : c.kind === 'kpi' ? 'Governed KPI SQL' : c.verified ? `Verified query SQL · ${c.verified.name}` : c.kind === 'doc_sql' ? 'Generated SQL (DuckDB, over your file)' : 'Generated SQL'}</summary><SqlBlock sql={c.sql} /></details>}
                    {resultActions(c, id)}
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
