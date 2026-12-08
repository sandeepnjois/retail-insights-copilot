/*
 * Admin: the predictive model registry. Register a model by its endpoint, read its card and inputs, grant it to
 * personas, switch it on or off, health-check and test-run it.
 */
import { useCallback, useEffect, useState } from 'react'
import { adminApi, ApiError } from '../../api'
import type {
  DiscoveredModel, InputSchema, ModelDetail, ModelKind, ModelProtocol, ModelRegistryList, ModelRow, ModelTestResult,
} from '../../types'
import { DataTable } from '../DataTable'
import { CloseIcon } from '../Icons'
import { fmtDateTime, fmtInt, fmtMs } from './format'
import { plural } from '../../text'
import { useEscape } from './hooks'
import { uc, w } from '../../usecase'

type Personas = ModelRegistryList['personas']
const msg = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback)
const KIND_LABEL: Record<ModelKind, string> = { forecast: 'Forecast', simulation: 'What-if', other: 'Other' }
const EVENT_LABEL: Record<string, string> = {
  registered: 'Registered', updated: 'Edited', enabled: 'Enabled', disabled: 'Disabled', personas: 'Personas changed',
  refreshed: 'Contract refreshed', version_changed: 'Endpoint reports a new version',
}


function Health({ m }: { m: Pick<ModelRow, 'health_status' | 'health_latency_ms' | 'health_checked_at' | 'health_error'> }) {
  const label = m.health_status === 'ok' ? `OK · ${fmtMs(m.health_latency_ms)}` : m.health_status === 'error' ? 'Failing' : 'Not checked'
  return (
    <span className="model-health" title={m.health_error ?? (m.health_checked_at ? `Checked ${fmtDateTime(m.health_checked_at)}` : '')}>
      <span className={`dot ${m.health_status === 'ok' ? 'dot-done' : m.health_status === 'error' ? 'dot-error' : ''}`} />{label}
    </span>
  )
}

export function Toggle({ on, disabled, onChange, label }: { on: boolean; disabled?: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} className={`switch ${on ? 'on' : ''}`}
            disabled={disabled} onClick={(e) => { e.stopPropagation(); onChange(!on) }}>
      <span className="switch-knob" />
    </button>
  )
}

export function PersonaChecks({ personas, value, onChange }: { personas: Personas; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <div className="vq-personas">
      {personas.map((p) => (
        <label key={p.persona_code} className="check-label">
          <input type="checkbox" checked={value.includes(p.persona_code)}
                 onChange={(e) => onChange(e.target.checked ? [...value, p.persona_code] : value.filter((x) => x !== p.persona_code))} />
          {p.display_name}
        </label>
      ))}
    </div>
  )
}

/** The model's inputs as a table: name, type, allowed values / range, default, description. */
function InputsTable({ schema, scope }: { schema: InputSchema; scope: string | null }) {
  const props = Object.entries(schema.properties ?? {})
  if (!props.length) return <span className="muted small">No inputs described.</span>
  const required = new Set(schema.required ?? [])
  return (
    <table className="data-table model-inputs-table">
      <thead><tr><th>Input</th><th>Type</th><th>Allowed</th><th>Default</th></tr></thead>
      <tbody>
        {props.map(([name, p]) => (
          <tr key={name}>
            <td><code>{name}</code>{required.has(name) && <span className="status-warn small"> required</span>}
              {name === scope && <span className="pill pill-model small" title={`Filled with the user's ${uc.words.units}; values outside their access are refused`}> data scope</span>}
              {p.description && <div className="muted small">{p.description}</div>}</td>
            <td className="small">{Array.isArray(p.type) ? p.type.join(' | ') : p.type ?? 'any'}</td>
            <td className="small">{p.enum ? p.enum.map(String).join(', ') : p.minimum != null || p.maximum != null ? `${p.minimum ?? '…'} to ${p.maximum ?? '…'}` : ''}</td>
            <td className="small">{p.default == null ? '' : String(p.default)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** Inputs to start a test run from: each default, and an empty slot for required inputs without one. */
function sampleInputs(schema: InputSchema, scope: string | null): string {
  const out: Record<string, unknown> = {}
  for (const [name, p] of Object.entries(schema.properties ?? {})) {
    if (name === scope) continue
    if (p.default !== undefined) out[name] = p.default
    else if ((schema.required ?? []).includes(name)) out[name] = null
  }
  return JSON.stringify(out, null, 2)
}

/** Predictive models: forecasts and what-if models hosted outside the copilot, registered by their API endpoint. */
export function ModelsTab({ onOpenTurn }: { onOpenTurn: (messageId: string) => void }) {
  const [data, setData] = useState<ModelRegistryList | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [registering, setRegistering] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const load = useCallback(() => adminApi.models().then(setData).catch((e) => setError(msg(e, 'Could not load the model registry.'))), [])
  useEffect(() => { load() }, [load])

  const toggle = async (m: ModelRow, enabled: boolean) => {
    setBusy(m.model_id); setError(null)
    try { await adminApi.setModelEnabled(m.model_id, enabled) } catch (e) { setError(msg(e, 'Could not change the model.')) }
    finally { setBusy(null); load() }
  }

  const items = data?.items ?? []
  const personaName = (code: string) => data?.personas.find((p) => p.persona_code === code)?.display_name ?? code
  const runs = items.reduce((n, m) => n + (m.runs ?? 0), 0)
  const errors = items.reduce((n, m) => n + (m.errors ?? 0), 0)
  return (
    <div className="usage">
      <div className="stats">
        <div className="stat"><div className="stat-label">Registered models</div><div className="stat-value">{fmtInt(items.length)}</div>
          <div className="stat-sub">{items.filter((m) => m.enabled).length} enabled for agents</div></div>
        <div className="stat"><div className="stat-label">Endpoints healthy</div>
          <div className="stat-value">{items.filter((m) => m.health_status === 'ok').length} / {items.length}</div>
          <div className="stat-sub">{items.filter((m) => m.health_status === 'error').length} failing at the last check</div></div>
        <div className="stat"><div className="stat-label">Runs by agents</div><div className="stat-value">{fmtInt(runs)}</div>
          <div className="stat-sub">{errors ? <span className="status-bad">{errors} failed</span> : 'none failed'}</div></div>
        <div className="stat"><div className="stat-label">Feedback on model answers</div>
          <div className="stat-value">👍 {fmtInt(items.reduce((n, m) => n + (m.thumbs_up ?? 0), 0))} · 👎 {fmtInt(items.reduce((n, m) => n + (m.thumbs_down ?? 0), 0))}</div>
          <div className="stat-sub">answers that cited a model estimate</div></div>
      </div>
      <section className="card flush">
        <header className="card-head vq-head">
          <span className="muted small">Models run where they are hosted; the copilot calls them over their API contract. Only enabled models granted to a persona are offered to its users.</span>
          <button type="button" className="btn primary" onClick={() => setRegistering(true)}>Register a model</button>
        </header>
        {error && <div className="admin-empty error-text">{error}</div>}
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr>
              <th>Model</th><th>Endpoint</th><th>Personas</th><th>Health</th><th className="num">Runs</th><th>Last used</th><th>Enabled</th>
            </tr></thead>
            <tbody>
              {items.map((m) => (
                <tr key={m.model_id} tabIndex={0} className={`clickable ${m.enabled ? '' : 'is-off'}`} onClick={() => setOpen(m.model_id)}
                    onKeyDown={(e) => e.key === 'Enter' && setOpen(m.model_id)}>
                  <td className="question-cell">
                    <div className="clamp"><strong>{m.name}</strong> <span className={`kind-badge kind-${m.kind}`}>{KIND_LABEL[m.kind]}</span>
                      {m.model_version && <span className="muted small"> · v{m.model_version}</span>}</div>
                    <div className="muted small clamp">{m.description}</div>
                  </td>
                  <td className="small"><code>{m.model_key}</code><div className="muted clamp" title={m.endpoint_url}>{m.protocol} · {m.endpoint_url}</div></td>
                  <td className="small">{m.personas.length ? m.personas.map(personaName).join(', ') : <span className="status-warn">nobody</span>}</td>
                  <td className="small nowrap"><Health m={m} /></td>
                  <td className="num">{fmtInt(m.runs)}{m.errors ? <div className="status-bad small">{m.errors} failed</div> : null}</td>
                  <td className="small nowrap">{m.last_used_at ? fmtDateTime(m.last_used_at) : <span className="muted">never</span>}</td>
                  <td><Toggle on={m.enabled} disabled={busy === m.model_id} label={`${m.enabled ? 'Disable' : 'Enable'} ${m.name}`}
                              onChange={(v) => toggle(m, v)} /></td>
                </tr>
              ))}
              {data && items.length === 0 && (
                <tr><td colSpan={7} className="muted center">No models registered. Register one by its endpoint URL.</td></tr>
              )}
            </tbody>
          </table>
        </div>
        {!data && !error && <div className="table-foot"><span className="muted small">Loading…</span></div>}
      </section>
      {open && data && <ModelDrawer modelId={open} list={data} onClose={() => setOpen(null)} onChanged={load}
                                    onOpenTurn={(id) => { setOpen(null); onOpenTurn(id) }} />}
      {registering && data && <RegisterDrawer list={data} onClose={() => setRegistering(false)}
                                              onRegistered={(id) => { setRegistering(false); load(); setOpen(id) }} />}
    </div>
  )
}

function ModelDrawer({ modelId, list, onClose, onChanged, onOpenTurn }: {
  modelId: string; list: ModelRegistryList; onClose: () => void; onChanged: () => void; onOpenTurn: (messageId: string) => void
}) {
  const [m, setM] = useState<ModelDetail | null>(null)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [examples, setExamples] = useState('')
  const [endpoint, setEndpoint] = useState('')
  const [secret, setSecret] = useState('')
  const [timeout, setTimeoutMs] = useState(20000)
  const [personas, setPersonas] = useState<string[]>([])
  const [inputs, setInputs] = useState('{}')
  const [units, setUnits] = useState('')
  const [result, setResult] = useState<ModelTestResult | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  useEscape(onClose)

  const reload = useCallback(() => adminApi.model(modelId).then((d) => {
    setM(d); setName(d.name); setDescription(d.description); setExamples(d.examples.join('\n')); setEndpoint(d.endpoint_url)
    setSecret(d.auth_secret_ref ?? ''); setTimeoutMs(d.timeout_ms); setPersonas(d.personas)
    return d
  }).catch((e) => setError(msg(e, 'Could not load the model.'))), [modelId])
  useEffect(() => { reload().then((d) => d && setInputs(sampleInputs(d.input_schema, d.scope_input))) }, [reload])

  const run = async (label: string, fn: () => Promise<string | void>) => {
    setBusy(label); setError(null); setNote(null)
    try { const n = await fn(); if (n) setNote(n) } catch (e) { setError(msg(e, 'That did not work.')) } finally { setBusy(null) }
  }
  const save = () => run('save', async () => {
    await adminApi.editModel(modelId, {
      name: name.trim(), description: description.trim(), endpoint_url: endpoint.trim(), auth_secret_ref: secret || null,
      timeout_ms: timeout, examples: examples.split('\n').map((s) => s.trim()).filter(Boolean),
    })
    await reload(); onChanged()
    return 'Saved.'
  })
  const savePersonas = () => run('personas', async () => {
    await adminApi.setModelPersonas(modelId, personas)
    await reload(); onChanged()
    return personas.length ? 'Personas saved: their users get the model on their next question.' : 'No persona may use the model now.'
  })
  const health = () => run('health', async () => {
    const h = await adminApi.checkModel(modelId)
    await reload(); onChanged()
    return h.status === 'ok' ? `Healthy · ${fmtMs(h.latency_ms)}${h.version ? ` · reports v${h.version}` : ''}` : `Failing: ${h.error}`
  })
  const refresh = () => run('refresh', async () => {
    const r = await adminApi.refreshModel(modelId)
    await reload(); onChanged()
    return `Contract re-read: v${r.version ?? '?'}${r.previous_version && r.previous_version !== r.version ? ` (was v${r.previous_version})` : ''}` +
      (r.schema_changed ? '. The inputs changed.' : '. Inputs unchanged.')
  })
  const enable = (on: boolean) => run('enable', async () => {
    await adminApi.setModelEnabled(modelId, on)
    await reload(); onChanged()
    return on ? 'Enabled: agents can use it for the personas granted.' : 'Disabled: agents no longer see it.'
  })
  const remove = () => run('delete', async () => {
    if (!window.confirm(`Remove “${m?.name}” from the registry? Agents stop using it at once; its past runs stay in the audit log.`)) return
    await adminApi.deleteModel(modelId)
    onChanged(); onClose()
  })
  const test = () => run('test', async () => {
    let parsed: Record<string, unknown>
    try { parsed = JSON.parse(inputs || '{}') } catch { throw new ApiError(422, 'The inputs are not valid JSON.') }
    setResult(await adminApi.testModel(modelId, parsed, units.split(/[\s,]+/).filter(Boolean)))
  })

  const d = m?.descriptor
  const metrics = Object.entries(d?.training?.metrics ?? {})
  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="drawer trace-drawer" role="dialog" aria-modal="true" aria-labelledby="model-title" onMouseDown={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div className="turn-head">
            <h2 id="model-title" className="clamp">{m ? m.name : 'Loading…'}</h2>
            {m && (
              <div className="muted small model-meta">
                <span className={`kind-badge kind-${m.kind}`}>{KIND_LABEL[m.kind]}</span>
                <code>{m.model_key}</code>{m.model_version && <> · v{m.model_version}</>} · {m.protocol}
                {' '}· <Health m={m} /> · {m.enabled ? <span className="status-ok">enabled</span> : <span className="muted">disabled</span>}
                {' '}· {fmtInt(m.runs)} runs
              </div>
            )}
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><CloseIcon /></button>
        </header>
        <div className="drawer-body vq-body">
          {error && <div className="notice notice-bad">{error}</div>}
          {note && <div className="notice notice-ok">{note}</div>}
          {!m && !error && <div className="muted">Loading…</div>}
          {m && (
            <div className="vq-grid">
              <div className="vq-form">
                <div className="vq-actions">
                  <button type="button" className={`btn ${m.enabled ? '' : 'primary'}`} onClick={() => enable(!m.enabled)} disabled={!!busy}>
                    {busy === 'enable' ? 'Checking…' : m.enabled ? 'Disable' : 'Enable'}</button>
                  <button type="button" className="btn" onClick={health} disabled={!!busy}>{busy === 'health' ? 'Checking…' : 'Health check'}</button>
                  {m.protocol === 'ric-model/v1' && (
                    <button type="button" className="btn" onClick={refresh} disabled={!!busy}
                            title="Re-read the endpoint's descriptor: input schema, version and model card">{busy === 'refresh' ? 'Reading…' : 'Refresh contract'}</button>
                  )}
                  <span className="vq-spacer" />
                  <button type="button" className="btn" onClick={remove} disabled={!!busy}>Remove</button>
                </div>
                <div className="field">Personas that may use it <span className="muted">(none ticked = nobody)</span>
                  <PersonaChecks personas={list.personas} value={personas} onChange={setPersonas} />
                  <div><button type="button" className="btn" onClick={savePersonas} disabled={!!busy}>Save personas</button></div>
                </div>
                <label className="field">Name <span className="muted">(what agents and admins call it)</span>
                  <input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />
                </label>
                <label className="field">Description <span className="muted">(what it answers and how; the agent reads this to choose a model)</span>
                  <textarea rows={4} value={description} onChange={(e) => setDescription(e.target.value)} />
                </label>
                <label className="field">Example questions <span className="muted">(one per line)</span>
                  <textarea rows={3} value={examples} onChange={(e) => setExamples(e.target.value)} />
                </label>
                <label className="field">Endpoint URL
                  <input value={endpoint} onChange={(e) => setEndpoint(e.target.value)} />
                </label>
                <div className="inline-fields">
                  <label className="field">Token from <span className="muted">(environment variable)</span>
                    <select value={secret} onChange={(e) => setSecret(e.target.value)}>
                      <option value="">No token</option>
                      {[...new Set([...list.secret_refs, ...(m.auth_secret_ref ? [m.auth_secret_ref] : [])])].map((s) => <option key={s}>{s}</option>)}
                    </select>
                  </label>
                  <label className="field">Timeout (ms)
                    <input type="number" min={1000} max={120000} step={1000} value={timeout} onChange={(e) => setTimeoutMs(Number(e.target.value))} />
                  </label>
                </div>
                <div className="vq-actions"><button type="button" className="btn" onClick={save} disabled={!!busy}>{busy === 'save' ? 'Saving…' : 'Save details'}</button></div>

                <div className="field">Inputs <span className="muted">({m.protocol === 'ric-model/v1' ? 'from the endpoint’s descriptor' : 'entered at registration'}; every call is checked against them)</span>
                  <InputsTable schema={m.input_schema} scope={m.scope_input} />
                </div>
              </div>

              <div className="vq-side">
                <section>
                  <h4>Test run</h4>
                  <div className="vq-form">
                    <label className="field">Inputs (JSON)
                      <textarea className="mono" rows={7} value={inputs} onChange={(e) => setInputs(e.target.value)} spellCheck={false} />
                    </label>
                    {m.scope_input && (
                      <label className="field">{w('units', true)} <span className="muted">(ids; blank = every {uc.words.unit}; agents always use the user's own)</span>
                        <input value={units} onChange={(e) => setUnits(e.target.value)} placeholder="ids, comma separated" />
                      </label>
                    )}
                    <div className="vq-actions"><button type="button" className="btn primary" onClick={test} disabled={!!busy}>{busy === 'test' ? 'Running…' : 'Run'}</button>
                      <span className="muted small">Not recorded as usage.</span></div>
                  </div>
                  {result && (
                    <div className="model-result">
                      <p className="small"><strong>{result.title || 'Result'}</strong> <span className="muted">· v{result.version} · {fmtMs(result.duration_ms)} · {plural(result.rows.length, 'row')}</span></p>
                      {result.warnings.length > 0 && <ul className="model-warn">{result.warnings.map((w) => <li key={w}>⚠ {w}</li>)}</ul>}
                      <DataTable columns={result.columns} rows={result.rows} />
                      {result.assumptions.length > 0 && <ul className="model-notes">{result.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>}
                      <details><summary className="small">Inputs sent and summary</summary>
                        <pre className="model-json">{JSON.stringify({ inputs: result.inputs, summary: result.summary }, null, 2)}</pre></details>
                    </div>
                  )}
                </section>
                {d && (
                  <section>
                    <h4>Model card</h4>
                    {d.training && (
                      <p className="small">Trained on {d.training.data}{d.training.period ? `, ${d.training.period}` : ''}
                        {d.training.fitted_at && <span className="muted"> · fitted {fmtDateTime(d.training.fitted_at)}</span>}</p>
                    )}
                    {metrics.length > 0 && (
                      <div className="model-inputs">{metrics.map(([k, v]) => <code key={k}>{k} = {Array.isArray(v) ? v.join('–') : String(v)}</code>)}</div>
                    )}
                    {!!d.limitations?.length && <ul className="model-notes">{d.limitations.map((l) => <li key={l}>{l}</li>)}</ul>}
                  </section>
                )}
                {m.recent_runs.length > 0 && (
                  <section>
                    <h4>Recent runs by agents</h4>
                    <table className="data-table">
                      <thead><tr><th>When</th><th>Question</th><th>Inputs</th><th /></tr></thead>
                      <tbody>
                        {m.recent_runs.map((r, i) => (
                          <tr key={i} className={r.status !== 'success' ? 'is-error' : ''}>
                            <td className="nowrap small">{fmtDateTime(r.created_at)}<div className="muted">{r.username}</div></td>
                            <td className="small"><div className="clamp">{r.question ?? ''}</div>
                              {r.error_message && <div className="error-text">{r.error_message}</div>}</td>
                            <td className="small"><code>{Object.entries(r.input.inputs ?? {}).map(([k, v]) => `${k}=${Array.isArray(v) ? v.join('|') : v}`).join(' ')}</code></td>
                            <td>{r.feedback_rating === 1 ? '👍' : r.feedback_rating === -1 ? '👎' : ''}
                              <button type="button" className="link-btn small" onClick={() => onOpenTurn(r.message_id)}> turn</button></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </section>
                )}
                <section>
                  <h4>Change log</h4>
                  <ul className="vq-evidence">
                    {m.events.map((e, i) => (
                      <li key={i} className="small">
                        <strong>{EVENT_LABEL[e.action] ?? e.action}</strong>
                        <span className="muted"> · {fmtDateTime(e.created_at)}{e.actor ? ` · ${e.actor}` : e.detail?.source === 'seed' ? ' · seed' : ''}</span>
                        {e.action === 'personas' && Array.isArray(e.detail.personas) && <div className="muted">{(e.detail.personas as string[]).join(', ') || 'nobody'}</div>}
                        {e.action === 'version_changed' && <div className="muted">registered v{String(e.detail.registered)}, endpoint reports v{String(e.detail.reported)}: refresh the contract</div>}
                      </li>
                    ))}
                  </ul>
                </section>
              </div>
            </div>
          )}
        </div>
      </aside>
    </div>
  )
}

function RegisterDrawer({ list, onClose, onRegistered }: {
  list: ModelRegistryList; onClose: () => void; onRegistered: (modelId: string) => void
}) {
  const [url, setUrl] = useState('')
  const [protocol, setProtocol] = useState<ModelProtocol>('ric-model/v1')
  const [secret, setSecret] = useState('')
  const [found, setFound] = useState<DiscoveredModel[] | null>(null)
  const [pick, setPick] = useState<DiscoveredModel | null>(null)
  const [personas, setPersonas] = useState<string[]>([])
  const [enabled, setEnabled] = useState(true)
  // manual registration (protocols without a descriptor)
  const [key, setKey] = useState('')
  const [name, setName] = useState('')
  const [kind, setKind] = useState<ModelKind>('simulation')
  const [description, setDescription] = useState('')
  const [schema, setSchema] = useState('{\n  "type": "object",\n  "properties": {}\n}')
  const [scope, setScope] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  useEscape(onClose)
  const selfDescribing = protocol === 'ric-model/v1'

  const discover = async () => {
    setBusy('discover'); setError(null); setNote(null); setFound(null); setPick(null)
    try {
      const r = await adminApi.discoverModels({ endpoint_url: url.trim(), protocol, auth_secret_ref: secret || null })
      if (selfDescribing) {
        setFound(r.models)
        const fresh = r.models.filter((x) => !x.registered_id)
        setPick(r.models.length === 1 ? r.models[0] : fresh[0] ?? null)
        if (r.errors?.length) setNote(`Skipped: ${r.errors.join('; ')}`)
      } else {
        setNote(r.health?.status === 'ok' ? `Endpoint reachable (${fmtMs(r.health.latency_ms)}). ${r.note ?? ''}` : `Endpoint check failed: ${r.health?.error}. ${r.note ?? ''}`)
        setFound([])
      }
    } catch (e) { setError(msg(e, 'Could not read the endpoint.')) } finally { setBusy(null) }
  }
  const register = async () => {
    setBusy('register'); setError(null)
    try {
      let body
      if (selfDescribing) {
        if (!pick) throw new ApiError(422, 'Pick a model to register.')
        body = { endpoint_url: pick.endpoint_url, protocol, auth_secret_ref: secret || null, personas, enabled }
      } else {
        let parsed: InputSchema
        try { parsed = JSON.parse(schema) } catch { throw new ApiError(422, 'The input schema is not valid JSON.') }
        body = { endpoint_url: url.trim(), protocol, auth_secret_ref: secret || null, personas, enabled, model_key: key.trim(),
                 name: name.trim(), kind, description: description.trim(), input_schema: parsed, scope_input: scope.trim() || null }
      }
      const r = await adminApi.registerModel(body)
      if (enabled && !r.enabled) window.alert(`Registered, but left disabled: the endpoint failed its health check (${r.health.error}).`)
      onRegistered(r.model_id)
    } catch (e) { setError(msg(e, 'Registration failed.')) } finally { setBusy(null) }
  }

  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="drawer trace-drawer" role="dialog" aria-modal="true" aria-labelledby="reg-title" onMouseDown={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div className="turn-head">
            <h2 id="reg-title">Register a model</h2>
            <div className="muted small">The model stays where it is hosted. The copilot stores its endpoint and contract, and calls it for the personas you grant.</div>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><CloseIcon /></button>
        </header>
        <div className="drawer-body vq-body">
          {error && <div className="notice notice-bad">{error}</div>}
          {note && <div className="notice">{note}</div>}
          <div className="vq-grid">
            <div className="vq-form">
              <label className="field">API contract
                <select value={protocol} onChange={(e) => { setProtocol(e.target.value as ModelProtocol); setFound(null); setPick(null) }}>
                  {list.protocols.map((p) => <option key={p} value={p}>{p === 'ric-model/v1' ? 'ric-model/v1 (self-describing)' : 'MLflow / Databricks serving (/invocations)'}</option>)}
                </select>
              </label>
              <label className="field">Endpoint URL <span className="muted">{selfDescribing ? '(a model, or a host’s /models catalog)' : '(the serving endpoint’s base URL)'}</span>
                <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://models.example.com/models/sales-forecast"
                       onKeyDown={(e) => e.key === 'Enter' && url && discover()} />
              </label>
              <label className="field">Token from <span className="muted">(environment variable named MODEL_*; the token itself is never stored)</span>
                <select value={secret} onChange={(e) => setSecret(e.target.value)}>
                  <option value="">No token</option>
                  {list.secret_refs.map((s) => <option key={s}>{s}</option>)}
                </select>
              </label>
              <div className="vq-actions"><button type="button" className="btn" onClick={discover} disabled={!url || !!busy}>{busy === 'discover' ? 'Reading…' : selfDescribing ? 'Read the endpoint' : 'Check the endpoint'}</button></div>

              {found && selfDescribing && found.length > 0 && (
                <div className="field">Models at this URL
                  <div className="model-pick">
                    {found.map((x) => (
                      <label key={x.model_key} className={`model-pick-row ${x.registered_id ? 'is-off' : ''}`}>
                        <input type="radio" name="pick" checked={pick?.model_key === x.model_key} disabled={!!x.registered_id} onChange={() => setPick(x)} />
                        <span><strong>{x.name}</strong> <span className={`kind-badge kind-${x.kind}`}>{KIND_LABEL[x.kind]}</span>
                          <span className="muted small"> · {x.model_key}{x.model_version ? ` · v${x.model_version}` : ''}{x.registered_id ? ' · already registered' : ''}</span>
                          <div className="muted small clamp">{x.description}</div></span>
                      </label>
                    ))}
                  </div>
                </div>
              )}
              {found && !selfDescribing && (
                <>
                  <div className="inline-fields">
                    <label className="field">Model key <input value={key} onChange={(e) => setKey(e.target.value)} placeholder="price-elasticity" /></label>
                    <label className="field">Kind
                      <select value={kind} onChange={(e) => setKind(e.target.value as ModelKind)}>
                        {list.kinds.map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
                      </select>
                    </label>
                  </div>
                  <label className="field">Name <input value={name} onChange={(e) => setName(e.target.value)} /></label>
                  <label className="field">Description <span className="muted">(what it answers; the agent reads this)</span>
                    <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} /></label>
                  <label className="field">Input schema <span className="muted">(JSON Schema of an object)</span>
                    <textarea className="mono" rows={8} value={schema} onChange={(e) => setSchema(e.target.value)} spellCheck={false} /></label>
                  <label className="field">Data-scope input <span className="muted">(optional: the input that takes {uc.words.unit} ids)</span>
                    <input value={scope} onChange={(e) => setScope(e.target.value)} placeholder="e.g. unit_ids" /></label>
                </>
              )}
              {found && (selfDescribing ? !!pick : true) && (
                <>
                  <div className="field">Personas that may use it <span className="muted">(none ticked = nobody)</span>
                    <PersonaChecks personas={list.personas} value={personas} onChange={setPersonas} />
                  </div>
                  <label className="check-label small"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
                    Enable now (only if the endpoint passes its health check)</label>
                  <div className="vq-actions"><button type="button" className="btn primary" onClick={register} disabled={!!busy}>{busy === 'register' ? 'Registering…' : 'Register'}</button></div>
                </>
              )}
            </div>
            <div className="vq-side">
              {pick ? (
                <>
                  <section>
                    <h4>Inputs</h4>
                    <InputsTable schema={pick.input_schema} scope={pick.scope_input} />
                  </section>
                  <section>
                    <h4>Model card</h4>
                    {pick.training && <p className="small">Trained on {pick.training.data}{pick.training.period ? `, ${pick.training.period}` : ''}</p>}
                    {pick.limitations.length > 0 && <ul className="model-notes">{pick.limitations.map((l) => <li key={l}>{l}</li>)}</ul>}
                    {pick.examples.length > 0 && <p className="small muted">Answers questions like: {pick.examples.map((e) => `“${e}”`).join(' · ')}</p>}
                  </section>
                </>
              ) : (
                <section>
                  <h4>The contract</h4>
                  <p className="small">A <code>ric-model/v1</code> endpoint describes itself (<code>GET</code> its URL: name, kind, version, input JSON Schema, model card), answers <code>GET /health</code>, and runs <code>POST /predict</code> with <code>{'{"inputs": {...}}'}</code>, returning a table, a summary, assumptions and warnings. See docs/model-contract.md.</p>
                  <p className="small muted">MLflow and Databricks model serving endpoints (<code>POST /invocations</code>) work too; enter their inputs by hand.</p>
                </section>
              )}
            </div>
          </div>
        </div>
      </aside>
    </div>
  )
}
