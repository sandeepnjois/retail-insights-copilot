import { useEffect, useState } from 'react'
import type { Step } from '../types'
import { AGENT_NAMES } from './AgentActivity'

/*
 * "Still working" pill, pinned to the bottom of the chat while an answer is in progress (position: sticky), so
 * the user sees progress even when the agent activity panel has scrolled out of view on a long answer. Shows
 * the step running now (the most specific one: a tool call inside an agent beats the delegation), or
 * "Writing the answer" once text streams, plus the elapsed time.
 */

function current(steps: Step[], writing: boolean): string {
  const running = steps.filter((s) => s.status === 'running')
  const step = [...running].reverse().find((s) => s.kind === 'tool_call') ?? running[running.length - 1]
  if (step) {
    const who = AGENT_NAMES[step.agent === 'copilot' && step.target ? step.target : step.agent] ?? step.agent
    const what = step.label.replace(/^Asking .*/, 'working on it')
    return `${who}: ${what}`
  }
  return writing ? 'Writing the answer' : 'Thinking'
}

export function WorkingIndicator({ steps, writing, startedAt }: { steps: Step[]; writing: boolean; startedAt: number }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  const s = Math.max(0, Math.round((now - startedAt) / 1000))
  const elapsed = s < 60 ? `${s}s` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
  const label = current(steps, writing)

  return (
    <div className="working" role="status" aria-live="polite" aria-label={`Working: ${label}`}>
      <span className="working-wave" aria-hidden="true"><i /><i /><i /><i /></span>
      <span className="working-label">{label}</span>
      <span className="working-time">{elapsed}</span>
    </div>
  )
}
