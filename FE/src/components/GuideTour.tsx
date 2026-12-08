import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import type { Me, RoleGuide } from '../types'
import type { GuideTab } from './RoleGuide'

/** One stop of the tour: a part of the screen (a [data-tour] element) or, without a target, a card in the middle. */
interface Step { id: string; target?: string; title: string; body: ReactNode; optional?: boolean }

const PAD = 6
const CARD_W = 340

const plural = (w: string) => (/s$/i.test(w) ? w : `${w}s`)

function steps(guide: RoleGuide | null, me: Me): Step[] {
  const caps = new Set(guide?.capabilities.map((c) => c.key))
  const ex = (key: string) => guide?.capabilities.find((c) => c.key === key)?.examples ?? []
  const examples = [...ex('data_analyst').slice(0, 1), ...ex('diagnostic_analyst').slice(0, 1), ...ex('knowledge_advisor').slice(0, 1)]
  const docs = guide ? plural(guide.knowledge.short) : 'documents'
  const role = guide?.persona.name ?? me.personas[0]?.display_name ?? 'your role'
  return [
    { id: 'welcome', title: `Welcome to ${guide?.usecase.name ?? 'the copilot'}`,
      body: <>
        <p>You're in the <strong>{role}</strong> role{guide?.scope.label ? <> for <strong>{guide.scope.label}</strong></> : null}.
          The copilot answers from the data of {guide?.usecase.organization || 'your organisation'}
          {guide?.data_period ? `, covering ${guide.data_period},` : ''} and from its {guide?.knowledge.name ?? 'documents'}.</p>
        <p className="muted">A one-minute tour of what you can do. Use the arrow keys or the buttons below.</p>
      </> },
    { id: 'composer', target: 'composer', title: 'Ask in plain language',
      body: <>
        <p>Type a question the way you would ask an analyst. For example:</p>
        {examples.length > 0 && <ul className="tour-examples">{examples.map((q) => <li key={q}>{q}</li>)}</ul>}
        <p className="muted">Enter sends; Esc stops an answer that's being written.</p>
      </> },
    { id: 'suggestions', target: 'suggestions', optional: true, title: 'Or start from a suggestion',
      body: <p>Questions picked for your role. Click one to ask it.</p> },
    { id: 'kpis', target: 'kpis', optional: true, title: 'Your KPIs at a glance',
      body: <p>Each card shows the current value and its status against target. Ask about any of them to dig in.</p> },
    ...(caps.has('document_analyst') ? [{ id: 'attach', target: 'attach', optional: true, title: 'Bring your own files',
      body: <p>Attach PDFs, slides, documents or spreadsheets (or drop them on the chat) and ask about them alongside
        your data.</p> }] : []),
    { id: 'voice', target: 'voice', optional: true, title: 'Talk instead of typing',
      body: <p>Dictate a question, or start voice mode to talk with the copilot and hear the answers read aloud.</p> },
    { id: 'answers', title: 'What an answer gives you',
      body: <ul className="tour-list">
        <li><strong>Sources</strong> for every number and rule: chips like [D1] for data and [S1] for {docs}. Hover one to
          see where it came from.</li>
        <li><strong>Tables and charts</strong> under the answer, with the rows one click away.</li>
        {caps.has('diagnostic_analyst') && <li><strong>Why-questions</strong> get a driver-tree diagnosis: which drivers
          moved, and where.</li>}
        {caps.has('scenario_analyst') && <li><strong>Forecasts and what-ifs</strong> from approved models, always labelled
          as estimates with a range.</li>}
        {caps.has('report_builder') && <li><strong>Files on request</strong>: ask for a deck, a document or a spreadsheet
          of the conversation and download it.</li>}
        <li><strong>Follow-up suggestions</strong> after each answer, and 👍 / 👎 to tell us how it did.</li>
      </ul> },
    { id: 'role-guide', target: 'role-guide', title: 'About your role',
      body: <p>Your KPIs and targets, the data you can query (with a preview of the rows), the {docs} you can read,
        what's outside your access, and example questions for everything the copilot can do.</p> },
    { id: 'new-chat', target: 'new-chat', optional: true, title: 'Your chats',
      body: <p>Start a new chat any time. Past chats stay in the sidebar, private to you; pin, rename or delete them from
        the ⋮ menu.</p> },
    { id: 'files', target: 'files', optional: true, title: 'Your files',
      body: <p>Every file you've attached, ready to reuse in another chat.</p> },
    { id: 'settings', target: 'settings', optional: true, title: 'Settings',
      body: <p>Answer length and style, the model that answers, theme, voice and a default focus.</p> },
    { id: 'switch-role', target: 'switch-role', optional: true, title: 'Try another role',
      body: <p>Go back to the roles to see the copilot as someone else, with their own data and {docs}.</p> },
    { id: 'done', target: 'guide', title: "You're all set",
      body: <p>Open this tour again from the Guide button whenever you like.</p> },
  ]
}

function rectOf(target?: string): DOMRect | null {
  if (!target) return null
  const el = document.querySelector<HTMLElement>(`[data-tour="${target}"]`)
  if (!el) return null
  const r = el.getBoundingClientRect()
  return r.width && r.height ? r : null
}

/** Where the card sits next to the highlighted element: below, above, right or left, whichever fits, kept on screen. */
function place(r: DOMRect | null, h: number): { left: number; top: number } {
  const vw = window.innerWidth, vh = window.innerHeight, m = 12
  if (!r) return { left: (vw - CARD_W) / 2, top: Math.max(m, (vh - h) / 2) }
  const clampX = (x: number) => Math.min(Math.max(m, x), vw - CARD_W - m)
  const clampY = (y: number) => Math.min(Math.max(m, y), vh - h - m)
  if (r.bottom + PAD + m + h <= vh) return { left: clampX(r.left), top: r.bottom + PAD + m }
  if (r.top - PAD - m - h >= 0) return { left: clampX(r.left), top: r.top - PAD - m - h }
  if (r.right + PAD + m + CARD_W <= vw) return { left: r.right + PAD + m, top: clampY(r.top) }
  return { left: clampX(r.left - PAD - m - CARD_W), top: clampY(r.top) }
}

/** The guided tour, started by the sidebar's Guide button (`run` counts its clicks). On a person's first few role
 *  entries (`hint`, decided per account), a bubble next to that button offers it; the tour never starts on its own. */
export function GuideTour({ me, guide, run, hint, onTaken, onDismiss, onOpenGuide, onNewChat }: {
  me: Me; guide: RoleGuide | null; run: number; hint: boolean
  onTaken: () => void                  // the tour was started: no more offers, in any role
  onDismiss: () => void                // "Not now": hide the offer for this visit
  onOpenGuide: (tab: GuideTab) => void; onNewChat: () => void
}) {
  const [list, setList] = useState<Step[] | null>(null)      // the running tour (steps present on screen)
  const [anchor, setAnchor] = useState<DOMRect | null>(null) // the Guide button, for the first-visit bubble
  const [i, setI] = useState(0)
  const [rect, setRect] = useState<DOMRect | null>(null)
  const [cardH, setCardH] = useState(220)
  const card = useRef<HTMLDivElement>(null)

  const end = useCallback(() => { setList(null); setI(0) }, [])

  const start = useCallback(() => {
    onTaken()
    onNewChat()                                   // the tour shows the start screen: suggestions, KPIs, composer
    setTimeout(() => {                            // after it renders: keep the steps whose element is on screen
      setList(steps(guide, me).filter((s) => !s.optional || rectOf(s.target)))
      setI(0)
    }, 150)
  }, [guide, me, onTaken, onNewChat])
  useEffect(() => { if (run > 0) start() }, [run])      // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {                               // place the first-visit bubble next to the Guide button
    if (!hint || list) return
    const at = () => setAnchor(rectOf('guide'))
    const id = requestAnimationFrame(at)
    window.addEventListener('resize', at)
    return () => { cancelAnimationFrame(id); window.removeEventListener('resize', at) }
  }, [hint, list])

  const step = list?.[i]
  const measure = useCallback(() => setRect(rectOf(step?.target)), [step])
  useLayoutEffect(() => {
    if (!step) return
    document.querySelector(`[data-tour="${step.target}"]`)?.scrollIntoView?.({ block: 'nearest' })
    const id = requestAnimationFrame(() => {     // measure once the layout has settled
      measure()
      if (card.current) setCardH(card.current.offsetHeight)
      card.current?.focus()
    })
    return () => cancelAnimationFrame(id)
  }, [step, measure])
  useEffect(() => {
    if (!list) return
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') end()
      else if (e.key === 'ArrowRight') setI((n) => Math.min(n + 1, list.length - 1))
      else if (e.key === 'ArrowLeft') setI((n) => Math.max(n - 1, 0))
    }
    window.addEventListener('keydown', key)
    window.addEventListener('resize', measure)
    window.addEventListener('scroll', measure, true)
    return () => {
      window.removeEventListener('keydown', key)
      window.removeEventListener('resize', measure)
      window.removeEventListener('scroll', measure, true)
    }
  }, [list, end, measure])

  const pos = place(rect, cardH)
  const last = list ? i === list.length - 1 : false
  return (
    <>
      {hint && !list && anchor && (
        <div className="guide-hint" role="status"
             style={{ left: anchor.right + 12, top: Math.max(12, anchor.top + anchor.height / 2 - 52) }}>
          <span>New here? Take a quick tour of what you can ask and do.</span>
          <span className="guide-hint-actions">
            <button type="button" className="btn btn-sm primary" onClick={start}>Start tour</button>
            <button type="button" className="link-btn" onClick={onDismiss}>Not now</button>
          </span>
        </div>
      )}

      {list && step && (
        <div className="tour" role="dialog" aria-modal="true" aria-labelledby="tour-title">
          <div className="tour-catch" onClick={end} />
          {rect
            ? <div className="tour-spot" style={{ left: rect.left - PAD, top: rect.top - PAD,
                                                  width: rect.width + 2 * PAD, height: rect.height + 2 * PAD }} />
            : <div className="tour-dim" />}
          <div ref={card} className="tour-card" tabIndex={-1} style={{ left: pos.left, top: pos.top, width: CARD_W }}>
            <div className="tour-count muted small">{i + 1} of {list.length}</div>
            <h3 id="tour-title">{step.title}</h3>
            <div className="tour-body">{step.body}</div>
            <div className="tour-actions">
              <button type="button" className="link-btn" onClick={end}>{last ? 'Close' : 'Skip tour'}</button>
              <span className="tour-nav">
                {i > 0 && <button type="button" className="btn btn-sm" onClick={() => setI(i - 1)}>Back</button>}
                {last
                  ? <button type="button" className="btn btn-sm primary" onClick={() => { end(); onOpenGuide('ask') }}>
                      Open the role guide</button>
                  : <button type="button" className="btn btn-sm primary" onClick={() => setI(i + 1)}>Next</button>}
              </span>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
