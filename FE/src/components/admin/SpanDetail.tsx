/*
 * Admin: everything about one trace span: timing, status, inputs and outputs (shown as a chat for LLM calls),
 * attributes and errors.
 */
import type { TraceSpan } from '../../types'
import { fmtInt, fmtMs, pretty } from './format'

type ChatMsg = { role: string; content: string; tool_calls?: { id?: string; function: { name: string; arguments: string } }[]; tool_call_id?: string }

const isChat = (v: unknown): v is { messages: ChatMsg[] } =>
  !!v && typeof v === 'object' && Array.isArray((v as { messages?: unknown }).messages)

function parseArgs(a: string) {
  try { return pretty(JSON.parse(a)) } catch { return a }
}

function Message({ m }: { m: ChatMsg }) {
  const content = typeof m.content === 'string' ? m.content : pretty(m.content)
  const long = m.role === 'system' || content.length > 1500
  const body = (
    <>
      {content && <pre className="msg-text">{content}</pre>}
      {m.tool_calls?.map((tc, i) => (
        <div key={tc.id ?? i} className="msg-toolcall">
          <div className="small"><strong>calls</strong> <code>{tc.function.name}</code></div>
          <pre className="json">{parseArgs(tc.function.arguments)}</pre>
        </div>
      ))}
    </>
  )
  return (
    <div className={`chat-msg role-${m.role}`}>
      <div className="chat-role">{m.role}{m.tool_call_id ? <span className="muted"> · result</span> : null}</div>
      {long ? <details><summary className="small muted">{content.length.toLocaleString()} characters</summary>{body}</details> : body}
    </div>
  )
}

function Json({ label, value }: { label: string; value: unknown }) {
  if (value == null) return null
  const text = pretty(value)
  return (
    <details className="json-block" open={text.length < 6000}>
      <summary>{label} <span className="muted small">{text.length.toLocaleString()} chars</span></summary>
      <pre className="json">{text}</pre>
    </details>
  )
}

/** Everything about one span: timing, status, inputs and outputs (as a chat for LLM calls), attributes, errors. */
export function SpanDetail({ span }: { span: TraceSpan | null }) {
  if (!span) return <div className="span-detail muted">Select a span to see its inputs and outputs.</div>
  const attrs = Object.entries(span.attributes ?? {})
  const out = span.outputs as ChatMsg | null
  return (
    <div className="span-detail">
      <header>
        <div className="span-detail-title">{span.name}</div>
        <div className="muted small">
          {span.type} · {span.service ?? 'unknown service'} · starts +{fmtMs(span.start_ms)} · takes <strong>{fmtMs(span.duration_ms)}</strong>
          {span.model && <> · {span.model}</>}
        </div>
        {span.token_usage && (
          <div className="small">tokens: {fmtInt(span.token_usage.input_tokens)} in · {fmtInt(span.token_usage.output_tokens)} out</div>
        )}
        {span.status === 'ERROR' && (
          <div className="status status-bad small">● error{span.status_message ? `: ${span.status_message}` : ''}</div>
        )}
      </header>

      {isChat(span.inputs) ? (
        <section>
          <h4>Messages sent ({span.inputs.messages.length})</h4>
          {span.inputs.messages.map((m, i) => <Message key={i} m={m} />)}
          <h4>Response</h4>
          {out && typeof out === 'object' && 'role' in out ? <Message m={out} /> : <Json label="Output" value={span.outputs} />}
        </section>
      ) : (
        <section>
          <Json label="Inputs" value={span.inputs} />
          <Json label="Outputs" value={span.outputs} />
        </section>
      )}

      {attrs.length > 0 && (
        <section>
          <h4>Attributes</h4>
          <dl className="attrs">
            {attrs.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{typeof v === 'string' ? v : JSON.stringify(v)}</dd></div>)}
          </dl>
        </section>
      )}

      {span.events.length > 0 && (
        <section>
          <h4>Events</h4>
          {span.events.map((e, i) => (
            <details key={i} className="json-block" open>
              <summary>{e.name}{typeof e.attributes['exception.message'] === 'string' ? `: ${e.attributes['exception.message']}` : ''}</summary>
              <pre className="json">{pretty(e.attributes['exception.stacktrace'] ?? e.attributes)}</pre>
            </details>
          ))}
        </section>
      )}
    </div>
  )
}
