/*
 * The document viewer: a panel on the right of the chat that shows a whole knowledge document (an SOP), opened from
 * a cited passage ("View full document" in Sources) or a reference in the answer. The cited section is highlighted
 * and scrolled into view; the rest of the document is there to read around it. The document comes from
 * GET /api/me/guide/sops/{id} (read with the person's own access, as in a chat) and is kept for the session.
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import type { GuideDocument } from '../types'
import { CloseIcon } from './Icons'
import { Markdown } from './Markdown'

export interface SopTarget { sopId: string; section: string | null; n: number }   // n: a new click re-scrolls

const cache = new Map<string, Promise<GuideDocument>>()
const load = (id: string) => {
  const key = id.toUpperCase()
  if (!cache.has(key)) cache.set(key, api.guideDocument(id).catch((e) => { cache.delete(key); throw e }))
  return cache.get(key)!
}

const HEADING = /^#{2,4}\s+(\d+(?:\.\d+)*)\.?\s/       // "### 5.2 Daily: Gap scans" -> 5.2

/** A top-level section split at its sub-headings, so one subsection can be highlighted. */
function parts(section: string, content: string): { section: string; text: string }[] {
  const out: { section: string; text: string }[] = [{ section, text: '' }]
  for (const line of content.split('\n')) {
    const m = line.match(HEADING)
    if (m) out.push({ section: m[1], text: line })
    else out[out.length - 1].text += (out[out.length - 1].text ? '\n' : '') + line
  }
  return out.filter((p) => p.text.trim())
}

/** Is `part` the cited section (a top-level citation highlights all of its parts)? */
function isCited(part: string, top: string, cited: string | null): boolean {
  if (!cited) return false
  if (!cited.includes('.')) return top === cited
  return part === cited || (cited.startsWith(`${part}.`) && part.includes('.'))
}

export function SopViewer({ target, onClose }: { target: SopTarget; onClose: () => void }) {
  const [doc, setDoc] = useState<GuideDocument | null>(null)
  const [error, setError] = useState<string | null>(null)
  const body = useRef<HTMLDivElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    let alive = true
    setError(null)
    if (doc && doc.id.toUpperCase() !== target.sopId.toUpperCase()) setDoc(null)
    load(target.sopId).then((d) => alive && setDoc(d)).catch((e) => alive && setError(e.message))
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target.sopId])

  // Bring the cited section into view (again on every click, even for the same document)
  useEffect(() => {
    if (!doc) return
    const r = requestAnimationFrame(() => {
      const hit = body.current?.querySelector('.sop-part.is-hl')
      if (hit) hit.scrollIntoView({ block: 'start', behavior: 'smooth' })
      else body.current?.scrollTo({ top: 0 })
    })
    return () => cancelAnimationFrame(r)
  }, [doc, target.n, target.section])

  useEffect(() => { closeRef.current?.focus({ preventScroll: true }) }, [])
  useEffect(() => {                          // Esc closes (not while typing: there Esc stops an answer)
    const key = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null
      if (e.key === 'Escape' && !(el && (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT'))) onClose()
    }
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onClose])

  const sections = useMemo(() => (doc?.sections ?? []).map((s) => ({ ...s, parts: parts(s.section, s.content) })), [doc])
  const meta = doc ? [doc.id, doc.version && `Version ${doc.version}`, doc.effective_date && `effective ${doc.effective_date}`,
                      doc.owner].filter(Boolean).join(' · ') : ''

  return (
    <aside className="sop-viewer" role="complementary" aria-label={doc ? `Document: ${doc.title}` : 'Document'}>
      <header className="sop-viewer-head">
        <div className="sop-viewer-titles">
          <div className="sop-viewer-title">{doc?.title ?? (error ? 'Document' : 'Opening the document…')}</div>
          {meta && <div className="muted small">{meta}</div>}
          {target.section && doc && <div className="sop-viewer-cited small">Highlighted: Section {target.section}</div>}
        </div>
        <button ref={closeRef} type="button" className="icon-btn" onClick={onClose} title="Close (Esc)"
                aria-label="Close the document"><CloseIcon /></button>
      </header>
      <div className="sop-viewer-body" ref={body}>
        {error && <div className="error-text small">{error}</div>}
        {!doc && !error && <div className="muted small"><span className="spinner" /> Loading…</div>}
        {sections.map((s) => (
          <section key={s.section} className="sop-sec">
            <h3 className="sop-sec-title">{s.section}. {s.title || `Section ${s.section}`}</h3>
            {s.parts.map((p, i) => (
              <div key={`${p.section}-${i}`} className={`sop-part ${isCited(p.section, s.section, target.section) ? 'is-hl' : ''}`}>
                <Markdown text={p.text} />
              </div>
            ))}
          </section>
        ))}
      </div>
    </aside>
  )
}
