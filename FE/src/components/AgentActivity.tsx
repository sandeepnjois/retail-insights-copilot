/*
 * Agent activity under a question: the live view while a turn runs (the orchestrator's delegations with each
 * agent's MCP tool calls nested under them) and the history view of a finished answer (which agents answered, with
 * the full audit on demand).
 */
import { useEffect, useState } from 'react'
import { api } from '../api'
import type { Block, Step, ToolCallAudit } from '../types'
import { toolTitle, useAgentNames } from '../agents'
import { SqlBlock } from './Sql'
import { plural } from '../text'

const AGENT_ICON: Record<string, string> = {
  copilot: '◆', data_analyst: '▦', knowledge_advisor: '❏', document_analyst: '⎘', viz_designer: '◔', scenario_analyst: '◇',
  diagnostic_analyst: '⑂', report_builder: '▤', kpi_catalog: '≡', alerts: '◉',
}

/** Three dots that rise and fall in turn: something is being worked on. */
export function WorkingDots() {
  return <span className="working-dots" aria-hidden="true"><i /><i /><i /></span>
}

/** A tool call as people read it: the MCP title ("SQL query"), the tool's name on hover. */
function ToolTag({ name, title }: { name?: string; title?: string }) {
  return <span className="tool-tag" title={name}>{toolTitle(name, title)}</span>
}

function StatusDot({ status }: { status: Step['status'] | string }) {
  return <span className={`dot dot-${status === 'success' ? 'done' : status}`} aria-label={status} />
}

/** Live view: delegation steps (Copilot -> agent) with each agent's MCP tool calls nested under them. */
export function LiveActivity({ steps, running }: { steps: Step[]; running: boolean }) {
  const agentName = useAgentNames()
  const [open, setOpen] = useState(true)
  useEffect(() => { if (!running) setOpen(false) }, [running])
  if (!steps.length) {
    return running ? <div className="activity thinking" role="status"><span className="spinner" /> Thinking<WorkingDots /></div> : null
  }
  const roots = steps.filter((s) => !s.parent_id)
  const agents = [...new Set(roots.map((s) => s.target).filter(Boolean))] as string[]
  const toolCount = steps.filter((s) => s.parent_id || s.kind === 'lookup').length
  return (
    <div className={`activity ${running ? 'is-running' : ''}`}>
      <button type="button" className="activity-head" onClick={() => setOpen(!open)}>
        {running ? <span className="spinner" /> : <span className="check">✓</span>}
        <span>
          {running ? 'Working' : 'Worked'} with {agents.map(agentName).join(' + ') || 'agents'}
          {running && <WorkingDots />}
          <span className="muted"> · {plural(toolCount, 'tool call')}</span>
        </span>
        <span className="chev">{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <ol className="steps">
          {roots.map((r) => (
            <li key={r.id} className={`step agent-${r.target}`}>
              <div className="step-row">
                <StatusDot status={r.status} />
                <span className="agent-badge">{AGENT_ICON[r.target ?? ''] ?? '•'} {agentName(r.target)}</span>
                <span className="step-label">
                  {r.status === 'running' ? <>{r.kind === 'lookup' ? 'looking up' : 'working'}<WorkingDots /></>
                    : r.status === 'error' ? 'failed' : r.kind === 'lookup' ? 'found' : 'replied'}
                </span>
                {r.duration_ms ? <span className="muted small">{(r.duration_ms / 1000).toFixed(1)}s</span> : null}
              </div>
              {r.detail && <div className="step-detail">“{r.detail}”</div>}
              <ul className="substeps">
                {steps.filter((s) => s.parent_id === r.id).map((s) => (
                  <li key={s.id} className="substep">
                    <StatusDot status={s.status} />
                    <ToolTag name={s.tool} title={s.tool_title} />
                    <span className="step-label">{s.label}</span>
                    {s.source_ids?.length ? <span className="src-ids">{s.source_ids.join(' ')}</span> : null}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}

/** History view: which agents answered (from tool_use blocks); full audit trail on demand. */
export function HistoryActivity({ blocks, messageId, stopped = false }: { blocks: Block[]; messageId: string; stopped?: boolean }) {
  const agentName = useAgentNames()
  const [open, setOpen] = useState(false)
  const [trace, setTrace] = useState<ToolCallAudit[] | null>(null)
  const uses = blocks.filter((b) => b.type === 'tool_use') as Extract<Block, { type: 'tool_use' }>[]
  if (!uses.length) return null
  const agents = [...new Set(uses.map((u) => agentName(u.name)))]
  const toggle = async () => {
    setOpen(!open)
    if (!trace) setTrace(await api.toolCalls(messageId).catch(() => []))
  }
  return (
    <div className="activity">
      <button type="button" className="activity-head" onClick={toggle}>
        <span className={stopped ? 'check is-stopped' : 'check'}>{stopped ? '■' : '✓'}</span>
        <span>{stopped ? 'Stopped while working with' : 'Worked with'} {agents.join(' + ')}</span>
        <span className="chev">{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <ul className="audit">
          {trace === null && <li className="muted">Loading audit trail…</li>}
          {trace?.length === 0 && <li className="muted">No audit records for this message.</li>}
          {trace?.map((t) => (
            <li key={t.tool_use_id} className={`audit-row agent-${t.agent_name}`}>
              <div className="step-row">
                <StatusDot status={t.status} />
                <span className="agent-badge">{agentName(t.agent_name)}</span>
                <ToolTag name={t.tool_name} />
                <span className="muted small">
                  {t.row_count != null ? `${plural(t.row_count, 'row')} · ` : ''}{t.duration_ms != null ? `${t.duration_ms} ms` : ''}
                  {t.data_scope?.length ? ` · scope ${t.data_scope.join(',')}` : ''}
                </span>
              </div>
              {t.sql_text && <details><summary>SQL</summary><SqlBlock sql={t.sql_text} /></details>}
              {t.error_message && <div className="error-text small">{t.error_message}</div>}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
