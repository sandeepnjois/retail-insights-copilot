import { useEffect, useRef, useState, type RefObject } from 'react'
import { api } from '../api'
import type { ChartBlock, CitationBlock, Message, Step } from '../types'
import { HistoryActivity, LiveActivity } from './AgentActivity'
import { Chart } from './Chart'
import { CheckIcon, CopyIcon, SpeakerIcon, StopIcon, ThumbDownIcon, ThumbUpIcon } from './Icons'
import { recording, speaker } from '../voice'
import { Markdown } from './Markdown'
import { Sources } from './Sources'

const textOf = (m: Message) =>
  m.content.filter((b) => b.type === 'text').map((b) => (b as { text: string }).text).join('\n\n')

export function UserMessage({ message }: { message: Message }) {
  return (
    <div className="msg msg-user">
      <div className="bubble">{textOf(message)}</div>
    </div>
  )
}

/** Read-aloud toggle for one answer (one shared player across the app). */
function ReadAloud({ messageId, root }: { messageId: string; root: RefObject<HTMLDivElement | null> }) {
  const [state, setState] = useState<'idle' | 'loading' | 'playing'>('idle')
  const [dictating, setDictating] = useState(recording.active)       // mic in use -> no read-aloud
  useEffect(() => speaker.subscribe((id, s) => setState(id === messageId ? s : 'idle')), [messageId])
  useEffect(() => recording.subscribe(setDictating), [])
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

export function AssistantMessage({ message, live }: {
  message: Message
  live?: { steps: Step[]; running: boolean; draft: string; charts: ChartBlock[] }
}) {
  const [sourcesOpen, setSourcesOpen] = useState(false)
  const [highlight, setHighlight] = useState<string | null>(null)
  const [rating, setRating] = useState<1 | -1 | null>(null)
  const [copied, setCopied] = useState(false)
  const textRef = useRef<HTMLDivElement>(null)
  const citations = message.content.filter((b) => b.type === 'citation') as CitationBlock[]
  const charts = live ? live.charts : (message.content.filter((b) => b.type === 'chart') as ChartBlock[])
  const text = live ? live.draft : textOf(message)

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
              : <HistoryActivity blocks={message.content} messageId={message.message_id} />}
        <div ref={textRef}>{text ? <Markdown text={text} onCite={cite} /> : null}</div>
        {live?.running && text && <span className="caret" />}
        {charts.map((c) => <Chart key={c.id} chart={c} sources={citations.filter((s) => c.source_ids?.includes(s.id ?? ''))} />)}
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
              {message.status === 'complete' && <ReadAloud messageId={message.message_id} root={textRef} />}
              <button type="button" className={`icon-btn ${rating === 1 ? 'on' : ''}`} title="Good response"
                      aria-label="Good response" onClick={() => rate(1)}><ThumbUpIcon /></button>
              <button type="button" className={`icon-btn ${rating === -1 ? 'on' : ''}`} title="Bad response"
                      aria-label="Bad response" onClick={() => rate(-1)}><ThumbDownIcon /></button>
              {message.latency_ms ? <span className="muted small">{(message.latency_ms / 1000).toFixed(1)}s</span> : null}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
