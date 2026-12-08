/*
 * One message in the chat: the user's question with its attachments (and their avatar, as in the sidebar), or the
 * assistant's answer with its activity, data cards, diagnosis, files, sources, read-aloud, feedback and follow-up
 * suggestions. The answer's opening line is highlighted in the colour of its outcome: red when what it reports is
 * red against target, green when all of it is green, blue otherwise.
 */
import { useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { api, modelLabel } from '../api'
import type { AlertBlock, AttachmentBlock, CacheMeta, ChartBlock, CitationBlock, FileBlock, Me, Message, Step } from '../types'
import { downloadUpload } from '../api'
import { formatBytes } from '../files'
import { AccountAvatar } from './AccountAvatar'
import { AlertCards } from './AlertCard'
import { FileChip } from './FileChip'
import { HistoryActivity, LiveActivity } from './AgentActivity'
import { Chart } from './Chart'
import { DiagnosisCard } from './Diagnosis'
import { CheckIcon, CopyIcon, SpeakerIcon, SteerIcon, StopIcon, ThumbDownIcon, ThumbUpIcon } from './Icons'
import { recording, speaker } from '../voice'
import { Markdown } from './Markdown'
import { OutputCards } from './Outputs'
import { Sources } from './Sources'

const textOf = (m: Message) =>
  m.content.filter((b) => b.type === 'text').map((b) => (b as { text: string }).text).join('\n\n')

export function UserMessage({ message, me }: { message: Message; me?: Me }) {
  const files = message.content.filter((b) => b.type === 'attachment') as AttachmentBlock[]
  return (
    <div className={`msg msg-user ${me ? 'has-avatar' : ''}`}>
      <div className="msg-user-body">
        {files.length > 0 && (
          <div className="msg-files">
            {files.map((f) => (
              <FileChip key={f.upload_id} name={f.filename} kind={f.doc_kind} meta={formatBytes(f.size_bytes)} title="Download"
                        onClick={() => downloadUpload(f).catch(() => {})} />
            ))}
          </div>
        )}
        <div className="bubble">{textOf(message)}</div>
      </div>
      {me && <AccountAvatar me={me} className="msg-user-avatar" />}
    </div>
  )
}

type Tone = 'alert' | 'good' | 'info'
const STATUS = /^(RED|AMBER|GREEN)$/i
// A status word stated as the outcome ("4.7%, amber, ...", "(red)", "status: GREEN"), not a band's name ("the red
// threshold", "green target")
const STATUS_WORD = /(?:^|[,(:;]\s*|\b(?:is|was|are|were|status|stays|remains)\s+)\**(red|amber|green)\**\b(?!\s*(?:threshold|target|band|zone|line|limit|cut|range|bound|light|flag))/gi

/** The colour of an answer's opening line: the GREEN / AMBER / RED status of the results it cites (the roll-up row
 *  when there is one), else the status it states in words. Any red -> alert, all green -> good, else info. */
function answerTone(text: string, sources: CitationBlock[]): Tone {
  const lead = text.trim().split(/\n\s*\n/)[0] ?? ''
  const byId = new Map(sources.filter((c) => c.id).map((c) => [c.id!, c]))
  const found: string[] = []
  for (const [, id] of lead.matchAll(/\[([DSUM]\d+)\]/g)) {
    const rows = byId.get(id)?.result?.rows ?? []
    const statusOf = (r: Record<string, unknown>) => {
      const k = Object.keys(r).find((x) => x.toLowerCase() === 'status')
      const v = k ? String(r[k] ?? '') : ''
      return STATUS.test(v) ? v.toUpperCase() : null
    }
    const roll = rows.find((r) => Object.values(r).some((v) => typeof v === 'string' && /^all \(total\)$/i.test(v)))
    const pick = (roll ? [roll] : rows).map(statusOf).filter(Boolean) as string[]
    found.push(...pick)
  }
  if (!found.length) for (const m of lead.matchAll(STATUS_WORD)) found.push(m[1].toUpperCase())
  if (found.includes('RED')) return 'alert'
  if (found.length && found.every((x) => x === 'GREEN')) return 'good'
  return 'info'
}

/** Notes the user sent while this answer was being written, which the copilot followed. */
function SteeredNotes({ notes }: { notes: string[] }) {
  if (!notes.length) return null
  return (
    <ul className="steered" aria-label="You steered this answer">
      {notes.map((n, i) => <li key={`${i}-${n}`}><SteerIcon size={12} /> <span className="muted">You added:</span> {n}</li>)}
    </ul>
  )
}

/** Read-aloud toggle for one answer (one shared player across the app). */
function ReadAloud({ messageId, root, auto }: { messageId: string; root: RefObject<HTMLDivElement | null>; auto?: boolean }) {
  const [state, setState] = useState<'idle' | 'loading' | 'playing'>('idle')
  const [dictating, setDictating] = useState(recording.active)       // mic in use -> no read-aloud
  useEffect(() => speaker.subscribe((id, s) => setState(id === messageId ? s : 'idle')), [messageId])
  useEffect(() => recording.subscribe(setDictating), [])
  // Settings > Voice > read answers aloud automatically: start once, when this answer has just completed
  const started = useRef(false)
  useEffect(() => {
    if (!auto || started.current || recording.active || !root.current) return
    started.current = true
    speaker.play(messageId, root.current).catch(() => {})
  }, [auto, messageId, root])
  const active = state !== 'idle'
  return (
    <>
    <button type="button" className={`icon-btn ${active ? 'on' : ''}`}
            title={dictating && !active ? 'Finish dictation to read aloud' : active ? 'Stop reading' : 'Read aloud'} aria-label={active ? 'Stop reading' : 'Read aloud'}
            aria-pressed={active} disabled={dictating && !active}
            onClick={() => (active ? speaker.stop() : root.current && speaker.play(messageId, root.current))}>
      {state === 'loading' ? <span className="spinner" /> : state === 'playing' ? <StopIcon size={13} /> : <SpeakerIcon />}
    </button>
    {active && <span className="read-hint" role="status">Reading aloud · click any sentence to jump</span>}
    </>
  )
}

/** "Reused answer from earlier": this answer came from the answer cache, with a way to answer it anew. */
function CachedNote({ cache, onRefresh }: { cache: CacheMeta; onRefresh?: () => void }) {
  const at = new Date(cache.cached_at)
  const today = at.toDateString() === new Date().toDateString()
  const when = at.toLocaleString('en-US', today ? { hour: 'numeric', minute: '2-digit' } : { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
  return (
    <div className="cached-note" title={`Reused for the same question in the same data scope: “${cache.question}”. Data, prompts and model are unchanged since.`}>
      <span aria-hidden>⚡</span> Answered {today ? 'earlier today' : 'earlier'} at {when}
      {onRefresh && <button type="button" className="link-btn" onClick={onRefresh}>Refresh</button>}
    </div>
  )
}

export function AssistantMessage({ message, live, followUps, suggesting, onFollowUp, onRefresh, autoRead }: {
  message: Message
  live?: { steps: Step[]; running: boolean; draft: string; charts: ChartBlock[]; sources: CitationBlock[]; files: FileBlock[]
           alerts: AlertBlock[]; steered?: string[] }
  followUps?: string[]                     // "ask next": only on the latest answer
  suggesting?: boolean
  onFollowUp?: (question: string) => void
  onRefresh?: () => void                   // a cached answer: answer anew (only on the latest answer)
  autoRead?: boolean                       // Settings: read this answer aloud now (it has just completed)
}) {
  const [sourcesOpen, setSourcesOpen] = useState(false)
  const [highlight, setHighlight] = useState<string | null>(null)
  const [rating, setRating] = useState<1 | -1 | null>(null)
  const [copied, setCopied] = useState(false)
  const textRef = useRef<HTMLDivElement>(null)
  const citations = live ? live.sources : (message.content.filter((b) => b.type === 'citation') as CitationBlock[])
  const charts = live ? live.charts : (message.content.filter((b) => b.type === 'chart') as ChartBlock[])
  const files = live ? live.files : (message.content.filter((b) => b.type === 'file') as FileBlock[])
  const alerts = live ? live.alerts : (message.content.filter((b) => b.type === 'alert') as AlertBlock[])
  const text = live ? live.draft : textOf(message)
  const tone = useMemo(() => answerTone(text, citations), [text, citations])
  const steered = live ? live.steered ?? [] : ((message.metadata?.steering as string[] | undefined) ?? [])

  const cite = (id: string) => {
    setHighlight(id)
    setSourcesOpen(true)
  }
  const rate = async (r: 1 | -1) => {
    setRating(r)
    await api.feedback(message.message_id, r).catch(() => setRating(null))
  }

  return (
    <div className={`msg msg-assistant ${message.status === 'error' ? 'is-error' : ''}`}>
      <div className="avatar" aria-hidden>◆</div>
      <div className="assistant-body">
        {live ? <LiveActivity steps={live.steps} running={live.running} />
              : <HistoryActivity blocks={message.content} messageId={message.message_id} stopped={message.status === 'cancelled'} />}
        {!live && !!message.metadata?.cache && <CachedNote cache={message.metadata.cache as CacheMeta} onRefresh={onRefresh} />}
        <SteeredNotes notes={steered} />
        <div ref={textRef} className={`answer-text tone-${tone}`}>{text ? <Markdown text={text} onCite={cite} sources={citations} /> : null}</div>
        {!live && message.status === 'cancelled' && (
          <div className="stopped-note" role="note"><StopIcon size={11} />
            {text ? 'You stopped this answer, so it is incomplete.' : 'You stopped this answer before it was written.'}
            {citations.length > 0 && ' The sources found so far are below.'}</div>
        )}
        {live?.running && text && <span className="caret" />}
        {citations.filter((c) => c.kind === 'diagnosis' && c.tree).map((c) => <DiagnosisCard key={c.id} source={c} />)}
        {charts.map((c) => <Chart key={c.id} chart={c} sources={citations.filter((s) => c.source_ids?.includes(s.id ?? ''))} />)}
        <OutputCards files={files} />
        <AlertCards alerts={alerts} />
        {!live && (
          <>
            <Sources citations={citations} open={sourcesOpen} setOpen={setSourcesOpen} highlight={highlight} />
            <div className="msg-actions">
              <button type="button" className={`icon-btn ${copied ? 'is-copied' : ''}`}
                      aria-label={copied ? 'Copied to clipboard' : 'Copy'} title={copied ? 'Copied!' : 'Copy'}
                      onClick={async () => {
                        await navigator.clipboard.writeText(text)
                        setCopied(true)
                        setTimeout(() => setCopied(false), 1600)
                      }}>
                {copied ? <CheckIcon /> : <CopyIcon />}
                {copied && <span className="copied-tip" role="status">Copied!</span>}
              </button>
              {message.status === 'complete' && <ReadAloud messageId={message.message_id} root={textRef} auto={autoRead} />}
              <button type="button" className={`icon-btn ${rating === 1 ? 'on' : ''}`} title="Good response"
                      aria-label="Good response" onClick={() => rate(1)}><ThumbUpIcon /></button>
              <button type="button" className={`icon-btn ${rating === -1 ? 'on' : ''}`} title="Bad response"
                      aria-label="Bad response" onClick={() => rate(-1)}><ThumbDownIcon /></button>
              {(message.model || message.latency_ms) ? (
                <span className="msg-meta muted small">
                  {message.model ? <span title={`Model: ${message.model}`}>{modelLabel(message.model)}</span> : null}
                  {message.model && message.latency_ms ? <span className="msg-meta-sep" aria-hidden>·</span> : null}
                  {message.latency_ms ? <span title="Time to the complete answer">{(message.latency_ms / 1000).toFixed(1)}s</span> : null}
                </span>
              ) : null}
            </div>
            {suggesting && !followUps?.length && (
              <div className="followups is-loading" aria-label="Loading suggested questions">
                <div className="followups-head">Ask next</div>
                {[0, 1, 2].map((i) => <div key={i} className="followup-skeleton" style={{ width: `${68 - i * 12}%` }} />)}
              </div>
            )}
            {followUps && followUps.length > 0 && onFollowUp && (
              <div className="followups" role="group" aria-label="Suggested next questions">
                <div className="followups-head">Ask next</div>
                {followUps.map((q) => (
                  <button key={q} type="button" className="followup" onClick={() => onFollowUp(q)}>
                    <span className="followup-arrow" aria-hidden>↳</span>{q}
                  </button>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
