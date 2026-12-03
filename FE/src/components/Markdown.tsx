import { Children, isValidElement, useRef, type ReactNode } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { downloadCsv } from '../csv'
import type { CitationBlock } from '../types'
import { CiteChip } from './CiteChip'
import { DownloadIcon } from './Icons'
import { referenceSource } from '../usecase'

const CITE = /\[([DSUM]\d+)\](?!\()/g                                  // [D1] / [S2] / [M1] -> source chips
const CITE_GROUP = /\[([DSUM]\d+(?:\s*[,;]\s*[DSUM]\d+)+)\]/g           // [D1, D2] -> [D1][D2]
const LABEL = /^[A-Z][^.!?\n]{2,48}:$/                                // "Recommended actions:" -> section header
// Knowledge-document references ("[<doc id> Sections 4.2, 4.3]"): the id pattern comes from the use-case pack
const SECTIONS = '(?:,?\\s+Sections?\\s+\\d+(?:\\.\\d+)*(?:\\s*(?:,|and|&|to|-|–)\\s*\\d+(?:\\.\\d+)*)*)?'
let refs: { bracket: RegExp; plain: RegExp } | null = null
const refPatterns = () => {
  const id = referenceSource()
  if (!id) return null
  refs ??= { bracket: new RegExp(`\\[([^[\\]]*${id}[^[\\]]*)\\](?!\\()`, 'g'), plain: new RegExp(`\\b${id}${SECTIONS}`, 'g') }
  return refs
}
const LINK = /(\[[^\]]*\]\([^)]*\))/                                  // existing markdown links stay intact

/** Normalise knowledge references and turn them into reference links the renderer shows in italics. */
function prepare(text: string): string {
  const t = text
    .replace(/§§\s?/g, 'Sections ')                     // older answers used section signs
    .replace(/§\s?/g, 'Section ')
    .replace(/\b(Sections?)\s+(?:Sections?\s+)+/g, '$1 ')  // "Section Section 4.2" -> "Section 4.2"
    .replace(CITE_GROUP, (_, ids: string) => ids.split(/[,;]/).map((i) => `[${i.trim()}]`).join(''))
    .replace(CITE, '[$1](#cite-$1)')
  const r = refPatterns()
  if (!r) return t
  return t.replace(r.bracket, '[$1](#ref)')
    .split(LINK).map((seg) => (LINK.test(seg) ? seg : seg.replace(r.plain, '[$&](#ref-inline)'))).join('')
}

function plain(node: ReactNode): string {
  return Children.toArray(node).map((c) =>
    typeof c === 'string' || typeof c === 'number' ? String(c)
      : isValidElement<{ children?: ReactNode }>(c) ? plain(c.props.children) : '').join('')
}

const Section = ({ children }: { children: ReactNode }) => (
  <div className="md-section" role="heading" aria-level={3}><span>{children}</span></div>
)

/** A markdown table with a CSV download (citation chips are left out of the exported cells). */
function DownloadableTable({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLTableElement>(null)
  const download = () => {
    const t = ref.current
    if (!t) return
    const cell = (c: Element) => {
      const clone = c.cloneNode(true) as Element
      clone.querySelectorAll('.cite').forEach((n) => n.remove())
      return (clone.textContent ?? '').replace(/\s+/g, ' ').trim()
    }
    const columns = [...t.querySelectorAll('thead th')].map(cell)
    const rows = [...t.querySelectorAll('tbody tr')].map((tr) =>
      Object.fromEntries([...tr.querySelectorAll('td')].map((td, i) => [columns[i] ?? `col${i + 1}`, cell(td)])))
    downloadCsv('summary-table.csv', columns, rows)
  }
  return (
    <div className="md-table">
      <button type="button" className="icon-btn md-table-dl" onClick={download} title="Download table (CSV)"
              aria-label="Download table as CSV"><DownloadIcon size={14} /></button>
      <div className="table-wrap"><table ref={ref}>{children}</table></div>
    </div>
  )
}

/** Markdown answer: [D1]/[S2] become source chips, knowledge references read as italic citations, headings and
 *  "Label:" lines become section headers, and tables can be downloaded. */
export function Markdown({ text, onCite, sources }: {
  text: string; onCite?: (id: string) => void; sources?: CitationBlock[]
}) {
  const byId = Object.fromEntries((sources ?? []).filter((c) => c.id).map((c) => [c.id!, c]))
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => <Section>{children}</Section>,
          h2: ({ children }) => <Section>{children}</Section>,
          h3: ({ children }) => <Section>{children}</Section>,
          h4: ({ children }) => <Section>{children}</Section>,
          p: ({ children }) => {
            const t = plain(children).trim()
            const kids = Children.toArray(children)
            const boldOnly = kids.length === 1 && isValidElement(kids[0]) && kids[0].type === 'strong' && t.length <= 50
            if (LABEL.test(t) || boldOnly) return <Section>{t.replace(/:$/, '')}</Section>
            return <p>{children}</p>
          },
          a: ({ href, children }) => {
            if (href?.startsWith('#cite-')) {
              const id = href.slice(6)
              return <CiteChip id={id} source={byId[id]} onCite={onCite}>{children}</CiteChip>
            }
            if (href === '#ref') return <em className="ref">[{children}]</em>
            if (href === '#ref-inline') return <em className="ref">{children}</em>
            return <a href={href} target="_blank" rel="noreferrer">{children}</a>
          },
          table: ({ children }) => <DownloadableTable>{children}</DownloadableTable>,
        }}
      >
        {prepare(text)}
      </ReactMarkdown>
    </div>
  )
}
