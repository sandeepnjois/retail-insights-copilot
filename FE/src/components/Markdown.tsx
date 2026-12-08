/*
 * Renders an answer's markdown: citation ids become CiteChips, knowledge references become reference links (named
 * by the document's title, not its id, and opening the document viewer in a chat), and tables get a CSV download.
 */
import { Children, createContext, isValidElement, useContext, useMemo, useRef, type ReactNode } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { downloadCsv } from '../csv'
import { docTitle, useDocTitles, useDocViewer } from '../docViewer'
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
let docId: RegExp | null = null
/** The document id inside a reference (the pack's id pattern), or null when the pack names none. */
const docIdPattern = () => {
  const id = referenceSource()
  if (!id) return null
  docId ??= new RegExp(`\\b${id}\\b`, 'i')
  return docId
}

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

/** What the source chips need; passed by context so the renderer's components below stay the same between renders.
 *  `docs`: document titles by id, from this answer's own sources. */
const Cites = createContext<{ byId: Record<string, CitationBlock>; docs: Record<string, string>; onCite?: (id: string) => void }>(
  { byId: {}, docs: {} })

/** A reference to a knowledge document ("<doc id> Section 5.2"), shown with the document's title instead of its
 *  id ("<document title>, Section 5.2"); in a chat, a click opens the document at
 *  that section. Without a known title the reference reads as before. */
function DocRef({ children, bracket }: { children?: ReactNode; bracket: boolean }) {
  const { docs } = useContext(Cites)
  const open = useDocViewer()
  useDocTitles()
  const text = plain(children)
  const re = docIdPattern()
  const m = re ? text.match(re) : null
  if (!m || m.index == null) return <em className="ref">{bracket ? <>[{children}]</> : children}</em>
  const id = m[0]
  const title = docs[id.toUpperCase()] ?? docTitle(id)
  const rest = text.slice(m.index + id.length).replace(/^[\s,:]+/, '').trim()
  const lead = text.slice(0, m.index).trim()
  const label = title ? [lead, rest ? `${title}, ${rest}` : title].filter(Boolean).join(' ') : text
  const section = rest.match(/Sections?\s+(\d+(?:\.\d+)*)/)?.[1] ?? null
  const where = `${id}${section ? ` Section ${section}` : ''}`
  const shown = bracket ? `[${label}]` : label
  const cls = title ? 'ref ref-doc' : 'ref'
  if (!open) return title ? <span className={cls} title={where}>{shown}</span> : <em className={cls}>{shown}</em>
  return (
    <button type="button" className={`${cls} ref-open`} onClick={() => open(id, section)}
            title={`${where}: open the full document`}>{title ? shown : <em>{shown}</em>}</button>
  )
}

function Link({ href, children }: { href?: string; children?: ReactNode }) {
  const { byId, onCite } = useContext(Cites)
  if (href?.startsWith('#cite-')) {
    const id = href.slice(6)
    return <CiteChip id={id} source={byId[id]} onCite={onCite}>{children}</CiteChip>
  }
  if (href === '#ref') return <DocRef bracket>{children}</DocRef>
  if (href === '#ref-inline') return <DocRef bracket={false}>{children}</DocRef>
  return <a href={href} target="_blank" rel="noreferrer">{children}</a>
}

// Defined once, not per render: a new component type on every render would remount the answer's paragraphs, and
// whatever holds on to their text (the read-aloud highlight, a selection) would lose it.
const COMPONENTS: Components = {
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
  a: ({ href, children }) => <Link href={href}>{children}</Link>,
  table: ({ children }) => <DownloadableTable>{children}</DownloadableTable>,
}
const PLUGINS = [remarkGfm]

/** Markdown answer: [D1]/[S2] become source chips, knowledge references read as italic citations, headings and
 *  "Label:" lines become section headers, and tables can be downloaded. */
export function Markdown({ text, onCite, sources }: {
  text: string; onCite?: (id: string) => void; sources?: CitationBlock[]
}) {
  const byId = useMemo(() => Object.fromEntries((sources ?? []).filter((c) => c.id).map((c) => [c.id!, c])), [sources])
  const docs = useMemo(() => Object.fromEntries((sources ?? []).filter((c) => c.doc_id && c.doc_title)
    .map((c) => [c.doc_id!.toUpperCase(), c.doc_title!])), [sources])
  const cites = useMemo(() => ({ byId, docs, onCite }), [byId, docs, onCite])
  const body = useMemo(() => prepare(text), [text])
  return (
    <div className="md">
      <Cites.Provider value={cites}>
        <ReactMarkdown remarkPlugins={PLUGINS} components={COMPONENTS}>{body}</ReactMarkdown>
      </Cites.Provider>
    </div>
  )
}
