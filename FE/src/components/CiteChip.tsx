import { useId, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import type { CitationBlock } from '../types'
import { uc, w } from '../usecase'
import { docIdOf, isKnowledge } from '../knowledge'
import { sourceTitle } from '../text'

/*
 * A citation chip ([D1] / [S2] / [U1] / [M1]) in an answer. Hover or keyboard focus shows what the source is
 * (kind, title, tables / knowledge section / file, a short excerpt); click opens it in the Sources panel.
 * The tooltip is portalled to <body> with fixed positioning, so the answer's scroll box never clips it.
 */

const KIND: Record<string, string> = { D: 'Data', S: 'Knowledge section', U: 'Your file', M: 'Model estimate' }
const section = () => `${w('knowledge_short', true)} section`
const TIP_W = 320

function describe(id: string, c?: CitationBlock): { kind: string; title: string; meta: string; excerpt: string } {
  const letter = id[0]
  if (!c) return { kind: KIND[letter] ?? 'Source', title: '', meta: '', excerpt: '' }
  const tables = (c.tables ?? []).map((t) => t.replace(/^tenant\./, ''))
  const rows = c.row_count ?? c.result?.rows.length
  let kind = letter === 'S' ? section() : KIND[letter] ?? 'Source', meta = ''
  if (c.kind === 'kpi') {
    kind = 'Data · governed KPI'
    meta = [rows != null && `${rows} row${rows === 1 ? '' : 's'}`, tables.join(', ')].filter(Boolean).join(' · ')
  } else if (c.kind === 'sql') {
    kind = 'Data · query result'
    meta = [rows != null && `${rows} row${rows === 1 ? '' : 's'}`, tables.join(', '),
            c.scope?.length ? `${uc.words.units} ${c.scope.join(', ')}` : ''].filter(Boolean).join(' · ')
  } else if (c.kind === 'doc_sql') {
    kind = 'Your file · query result'
    meta = [rows != null && `${rows} row${rows === 1 ? '' : 's'}`, (c.files ?? []).join(', ')].filter(Boolean).join(' · ')
  } else if (c.kind === 'model') {
    kind = 'Model estimate · not actuals'
    meta = [c.model_name && `${c.model_name}${c.model_version ? ` v${c.model_version}` : ''}`,
            c.scope?.length ? `${uc.words.units} ${c.scope.join(', ')}` : ''].filter(Boolean).join(' · ')
    const note = c.warnings?.[0] ?? ''
    return { kind, title: c.title ?? '', meta, excerpt: note.length > 160 ? `${note.slice(0, 157)}…` : note }
  } else if (c.kind === 'kpi_catalog') {
    kind = 'Data · KPI catalog'
    meta = `${c.kpis?.length ?? 0} KPI definition${c.kpis?.length === 1 ? '' : 's'} · governed`
  } else if (c.kind === 'doc') {
    meta = [c.filename, c.location].filter(Boolean).join(' · ')
  } else if (isKnowledge(c)) {
    kind = section()
    meta = [docIdOf(c), c.version && `v${c.version}`].filter(Boolean).join(' ')
  }
  if (c.reused) kind += ' · from earlier in this chat'
  const title = sourceTitle(c)
  const ex = (c.excerpt ?? c.quote ?? '').replace(/\s+/g, ' ').trim()
  return { kind, title, meta, excerpt: ex.length > 160 ? `${ex.slice(0, 157)}…` : ex }
}

export function CiteChip({ id, source, onCite, children }: {
  id: string; source?: CitationBlock; onCite?: (id: string) => void; children: ReactNode
}) {
  const ref = useRef<HTMLButtonElement>(null)
  const tipId = useId()
  const [pos, setPos] = useState<{ left: number; top: number; below: boolean } | null>(null)
  const d = describe(id, source)

  const show = () => {
    const r = ref.current?.getBoundingClientRect()
    if (!r) return
    const left = Math.min(Math.max(8, r.left + r.width / 2 - TIP_W / 2), window.innerWidth - TIP_W - 8)
    const below = r.top < 150                       // not enough room above: open downwards
    setPos({ left, top: below ? r.bottom + 6 : r.top - 6, below })
  }
  const hide = () => setPos(null)

  return (
    <>
      <button ref={ref} type="button" className={`cite cite-${id[0]}`} onClick={() => { hide(); onCite?.(id) }}
              onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide}
              aria-label={`Source ${id}: ${d.kind}${d.title ? `, ${d.title}` : ''}`}
              aria-describedby={pos ? tipId : undefined}>
        {children}
      </button>
      {pos && createPortal(
        <div id={tipId} role="tooltip" className={`cite-tip cite-tip-${id[0]} ${pos.below ? 'is-below' : ''}`}
             style={{ left: pos.left, top: pos.top, width: TIP_W }}>
          <div className="cite-tip-kind"><span className={`cite cite-${id[0]}`}>{id}</span>{d.kind}</div>
          {d.title && <div className="cite-tip-title">{d.title}</div>}
          {d.meta && <div className="cite-tip-meta">{d.meta}</div>}
          {d.excerpt && <div className="cite-tip-excerpt">“{d.excerpt}”</div>}
          {onCite && <div className="cite-tip-hint">Click to open in Sources</div>}
        </div>,
        document.body)}
    </>
  )
}
