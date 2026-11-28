import { useState } from 'react'
import { api } from '../api'
import type { ChartBlock, CitationBlock, Message, Step } from '../types'
import { HistoryActivity, LiveActivity } from './AgentActivity'
import { Chart } from './Chart'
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

export function AssistantMessage({ message, live }: {
  message: Message
  live?: { steps: Step[]; running: boolean; draft: string; charts: ChartBlock[] }
}) {
  const [sourcesOpen, setSourcesOpen] = useState(false)
  const [highlight, setHighlight] = useState<string | null>(null)
  const [rating, setRating] = useState<1 | -1 | null>(null)
  const [copied, setCopied] = useState(false)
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
        {text ? <Markdown text={text} onCite={cite} /> : null}
        {live?.running && text && <span className="caret" />}
        {charts.map((c) => <Chart key={c.id} chart={c} sources={citations.filter((s) => c.source_ids?.includes(s.id ?? ''))} />)}
        {!live && (
          <>
            <Sources citations={citations} open={sourcesOpen} setOpen={setSourcesOpen} highlight={highlight} />
            <div className="msg-actions">
              <button type="button" title="Copy" onClick={() => { navigator.clipboard.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 1200) }}>
                {copied ? 'Copied' : 'Copy'}
              </button>
              <button type="button" title="Good answer" className={rating === 1 ? 'on' : ''} onClick={() => rate(1)}>👍</button>
              <button type="button" title="Bad answer" className={rating === -1 ? 'on' : ''} onClick={() => rate(-1)}>👎</button>
              {message.latency_ms ? <span className="muted small">{(message.latency_ms / 1000).toFixed(1)}s</span> : null}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
