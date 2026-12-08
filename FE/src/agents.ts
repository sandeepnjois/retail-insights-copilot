// Display names for agents and tools: the one place the UI turns an internal key into words people read.
// Agent names come from the Agent Cards (GET /api/agents; the use-case profile can rename agents), tool names
// from the MCP tool titles carried on each step. Keys never reach the screen: an unknown one is humanised.
import { useEffect, useState } from 'react'
import { api } from './api'

// The copilot's own direct tools (no agent): the KPI catalog (`kpi_catalog` on live steps, `lookup_kpis` as a tool)
// and alerts (`alerts` on live steps, set_alert / edit_alert / change_alert as tools)
let names: Record<string, string> = { copilot: 'Copilot', kpi_catalog: 'KPI catalog', lookup_kpis: 'KPI catalog', alerts: 'Alerts' }
const OWN_TOOLS: Record<string, string> = { lookup_kpis: 'KPI catalog', set_alert: 'Alerts', edit_alert: 'Alerts', change_alert: 'Alerts' }
const listeners = new Set<() => void>()

const words = (key: string) => key.replace(/^ask_/, '').split(/[_\s]+/).filter(Boolean)

/** `diagnostic_analyst` / `ask_diagnostic_analyst` -> the card name, else "Diagnostic Analyst". */
export function agentName(key?: string | null): string {
  if (!key) return ''
  const k = key.replace(/^ask_/, '')
  return names[k] ?? words(k).map((w) => w[0].toUpperCase() + w.slice(1)).join(' ')
}

/** `run_sql` -> the MCP title when the step has one, else "Run sql". */
export function toolTitle(name?: string | null, title?: string | null): string {
  if (title) return title
  if (name && OWN_TOOLS[name]) return OWN_TOOLS[name]
  const w = words(name ?? '').join(' ')
  return w ? w[0].toUpperCase() + w.slice(1) : ''
}

/** Load the agent names once after sign-in; screens already showing re-render with them. */
export async function loadAgentNames(): Promise<void> {
  try {
    names = { ...names, ...(await api.agents()) }
    listeners.forEach((l) => l())
  } catch { /* keep the humanised fallback */ }
}

/** Re-renders the caller when the names arrive; returns `agentName`. */
export function useAgentNames(): typeof agentName {
  const [, bump] = useState(0)
  useEffect(() => {
    const l = () => bump((n) => n + 1)
    listeners.add(l)
    return () => { listeners.delete(l) }
  }, [])
  return agentName
}
