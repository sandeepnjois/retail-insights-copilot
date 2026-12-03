import { useEffect, useState, type ReactNode } from 'react'
import type { ChatModel } from '../types'
import { settingsStore, useSettings, type Settings } from '../settings'
import { CloseIcon } from './Icons'

/*
 * Settings (sidebar ⚙). Every change applies at once and is saved automatically (settings.ts). What each setting
 * changes is said next to it: appearance and voice speed act in this browser; answer style, numbers, focus and
 * custom instructions shape the next answers; voices and dictation language act on the next voice request.
 */

type Section = 'appearance' | 'answers' | 'voice' | 'startup'

function Segmented<T extends string>({ value, options, onChange, label }: {
  value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; label: string
}) {
  return (
    <div className="segmented" role="radiogroup" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={value === o.value} className={value === o.value ? 'on' : ''}
                onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  )
}

/** Models by provider, in the order the API lists them (the default's provider first). */
function modelGroups(models: ChatModel[]): [string, ChatModel[]][] {
  const groups = new Map<string, ChatModel[]>()
  for (const m of models) groups.set(m.group, [...(groups.get(m.group) ?? []), m])
  return [...groups.entries()]
}

function Switch({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} className={`switch ${on ? 'on' : ''}`} onClick={() => onChange(!on)}>
      <span className="switch-knob" />
    </button>
  )
}

function Row({ label, help, children, stacked }: { label: string; help?: ReactNode; children: ReactNode; stacked?: boolean }) {
  return (
    <div className={`setting ${stacked ? 'is-stacked' : ''}`}>
      <div className="setting-label">{label}</div>
      {help && <div className="setting-help">{help}</div>}
      <div className="setting-control">{children}</div>
    </div>
  )
}

export function SettingsPanel({ onClose }: { onClose: () => void }) {
  const s = useSettings()
  const opts = settingsStore.options
  const [section, setSection] = useState<Section>('appearance')
  const [, rerender] = useState(0)
  const [instructions, setInstructions] = useState(s.custom_instructions)
  const set = (patch: Partial<Settings>) => settingsStore.set(patch)

  useEffect(() => { settingsStore.load().then(() => { setInstructions(settingsStore.value.custom_instructions); rerender((n) => n + 1) }).catch(() => {}) }, [])
  const close = () => { settingsStore.flush().finally(onClose) }      // save what is pending, then close
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === 'Escape' && settingsStore.flush().finally(onClose)
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onClose])

  const sections: { id: Section; label: string }[] = [
    { id: 'appearance', label: 'Appearance' }, { id: 'answers', label: 'Answers' }, { id: 'voice', label: 'Voice' },
    ...(opts?.profiles.length ? [{ id: 'startup' as Section, label: 'Start-up' }] : []),
  ]
  const status = settingsStore.status === 'saving' ? 'Saving…' : settingsStore.status === 'saved' ? 'Saved' :
    settingsStore.status === 'error' ? `Not saved: ${settingsStore.error}` : 'Changes save automatically'

  return (
    <div className="fs-backdrop" onMouseDown={close}>
      <div className="settings-panel" role="dialog" aria-modal="true" aria-labelledby="settings-title" onMouseDown={(e) => e.stopPropagation()}>
        <header className="settings-head">
          <h2 id="settings-title">Settings</h2>
          <div className={`settings-status ${settingsStore.status === 'error' ? 'is-error' : ''}`} role="status">
            {status}
            <button type="button" className="icon-btn" onClick={close} aria-label="Close settings"><CloseIcon /></button>
          </div>
        </header>
        <div className="settings-body">
          <nav className="settings-nav" aria-label="Settings sections">
            {sections.map((x) => (
              <button key={x.id} type="button" className={section === x.id ? 'on' : ''} aria-current={section === x.id}
                      onClick={() => setSection(x.id)}>{x.label}</button>
            ))}
          </nav>
          <div className="settings-main">
            {section === 'appearance' && (
              <>
                <h3>Appearance</h3>
                <p className="section-sub">How the app looks in this browser and on your other devices.</p>
                <Row label="Theme" help="System follows your device's light or dark setting.">
                  <Segmented label="Theme" value={s.theme} onChange={(v) => set({ theme: v })}
                             options={[{ value: 'system', label: 'System' }, { value: 'light', label: 'Light' }, { value: 'dark', label: 'Dark' }]} />
                </Row>
                <Row label="Density" help="Compact fits more of the conversation on screen.">
                  <Segmented label="Density" value={s.density} onChange={(v) => set({ density: v })}
                             options={[{ value: 'comfortable', label: 'Comfortable' }, { value: 'compact', label: 'Compact' }]} />
                </Row>
                <Row label="Font">
                  <Segmented label="Font" value={s.font_family} onChange={(v) => set({ font_family: v })}
                             options={[{ value: 'default', label: 'Inter' }, { value: 'system', label: 'System' }, { value: 'serif', label: 'Serif' }]} />
                </Row>
                <Row label="Text size" help="The size of answers and messages.">
                  <Segmented label="Text size" value={s.font_size} onChange={(v) => set({ font_size: v })}
                             options={[{ value: 'small', label: 'Small' }, { value: 'medium', label: 'Medium' }, { value: 'large', label: 'Large' }]} />
                </Row>
              </>
            )}
            {section === 'answers' && (
              <>
                <h3>Answers</h3>
                <p className="section-sub">How the copilot writes answers for you. Applies from your next question; the numbers always come from your data.</p>
                {opts && opts.chat_models.length > 1 && (
                  <Row label="Model" help="The AI model that answers your questions. Each answer shows the model that wrote it.">
                    <select value={s.chat_model ?? opts.default_chat_model} aria-label="Model"
                            onChange={(e) => set({ chat_model: e.target.value === opts.default_chat_model ? null : e.target.value })}>
                      {modelGroups(opts.chat_models).map(([group, list]) => {
                        const options = list.map((m) => <option key={m.id} value={m.id}>{m.label}{m.default ? ' (default)' : ''}</option>)
                        return group ? <optgroup key={group} label={group}>{options}</optgroup> : options
                      })}
                    </select>
                  </Row>
                )}
                <Row label="Answer length" help={s.response_style === 'concise' ? 'The direct answer and its key figure, then a few bullets.'
                  : s.response_style === 'detailed' ? 'The answer, then drivers, comparisons and actions under headings.' : 'A short answer with the detail that matters.'}>
                  <Segmented label="Answer length" value={s.response_style} onChange={(v) => set({ response_style: v })}
                             options={[{ value: 'concise', label: 'Concise' }, { value: 'balanced', label: 'Balanced' }, { value: 'detailed', label: 'Detailed' }]} />
                </Row>
                <Row label="Numbers in answers" help={s.number_format === 'compact' ? 'Like 12.3k and 1.2M.' : 'Like 12,345 and 1,234,567.'}>
                  <Segmented label="Numbers" value={s.number_format} onChange={(v) => set({ number_format: v })}
                             options={[{ value: 'full', label: '12,345' }, { value: 'compact', label: '12.3k' }]} />
                </Row>
                {opts && opts.scope_items.length > 1 && (
                  <Row label="Default focus"
                       help={`Questions that name none of your ${opts.scope_unit} are about this one. Questions about all of them, or comparing them, stay as asked.`}>
                    <select value={s.focus_scope ?? ''} onChange={(e) => set({ focus_scope: e.target.value || null })} aria-label="Default focus">
                      <option value="">{`None (all my ${opts.scope_unit})`}</option>
                      {opts.scope_items.map((x) => <option key={x.id} value={x.id}>{x.name && x.name !== x.id ? `${x.id} ${x.name}` : x.id}</option>)}
                    </select>
                  </Row>
                )}
                <Row label="Show the queries" help="Open the SQL behind each data source in the Sources panel.">
                  <Switch label="Show the queries" on={s.show_sql} onChange={(v) => set({ show_sql: v })} />
                </Row>
                <Row stacked label="Custom instructions"
                     help="Anything else about how you like answers, e.g. “Lead with the headline number” or “Always end with one recommended action”. These shape the writing; they can't change what data you can see or how sources are cited.">
                  <textarea value={instructions} maxLength={1500} aria-label="Custom instructions"
                            placeholder="How would you like answers written?"
                            onChange={(e) => { setInstructions(e.target.value); set({ custom_instructions: e.target.value }) }} />
                  <div className="counter">{instructions.length} / 1500</div>
                </Row>
              </>
            )}
            {section === 'voice' && (
              <>
                <h3>Voice</h3>
                <p className="section-sub">Dictation, reading answers aloud and live voice calls.</p>
                <Row label="Dictation language" help="The language you speak into the microphone.">
                  <select value={s.stt_language} onChange={(e) => set({ stt_language: e.target.value })} aria-label="Dictation language">
                    {(opts?.stt_languages ?? [{ code: 'auto', name: 'Detect automatically' }]).map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
                  </select>
                </Row>
                <Row label="Read-aloud voice">
                  <select value={s.tts_voice ?? ''} onChange={(e) => set({ tts_voice: e.target.value || null })} aria-label="Read-aloud voice">
                    <option value="">{opts ? `${opts.default_tts_voice} (default)` : 'Default'}</option>
                    {(opts?.tts_voices ?? []).filter((v) => v !== opts?.default_tts_voice).map((v) => <option key={v} value={v}>{v}</option>)}
                  </select>
                </Row>
                <Row label="Reading speed" help={`${s.tts_speed.toFixed(2).replace(/0$/, '')}×`}>
                  <input type="range" min={0.75} max={1.5} step={0.05} value={s.tts_speed} aria-label="Reading speed"
                         onChange={(e) => set({ tts_speed: Number(e.target.value) })} />
                </Row>
                <Row label="Read answers aloud automatically" help="Each new answer is read out when it is complete.">
                  <Switch label="Read answers aloud automatically" on={s.auto_read_aloud} onChange={(v) => set({ auto_read_aloud: v })} />
                </Row>
                {opts?.live_voice_enabled && (
                  <Row label="Live voice" help="The voice that talks with you in a live voice call.">
                    <select value={s.live_voice ?? ''} onChange={(e) => set({ live_voice: e.target.value || null })} aria-label="Live voice">
                      <option value="">{`${opts.default_live_voice} (default)`}</option>
                      {opts.live_voices.filter((v) => v !== opts.default_live_voice).map((v) => <option key={v} value={v}>{v}</option>)}
                    </select>
                  </Row>
                )}
              </>
            )}
            {section === 'startup' && opts && (
              <>
                <h3>Start-up</h3>
                <p className="section-sub">What happens after you sign in.</p>
                <Row label="Open this profile" help="Skip the profile picker and start in this role. You can still switch roles from the sidebar.">
                  <select value={s.default_profile ?? ''} onChange={(e) => set({ default_profile: e.target.value || null })} aria-label="Default profile">
                    <option value="">Ask me each time</option>
                    {opts.profiles.map((p) => <option key={p.profile} value={p.profile}>{p.display_name} · {p.persona_name}</option>)}
                  </select>
                </Row>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
