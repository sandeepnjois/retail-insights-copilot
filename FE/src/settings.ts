import { useEffect, useState } from 'react'

/*
 * The user's settings (Settings panel; GET / PUT /api/me/settings, stored in app.user_preferences).
 *   appearance   theme, density, font, text size -> data-* attributes on <html>, read by index.css
 *   answers      answer style, number format, custom instructions, default focus -> the prompts (server side);
 *                show SQL -> the Sources panel opens each query
 *   voice        dictation language, read-aloud voice (server side); reading speed, auto read-aloud (here)
 *   start-up     default profile (opened after sign-in instead of the picker)
 *   notifications  alert emails, a chat channel webhook (returned masked), quiet hours (server side: alert delivery)
 * The last settings are kept in localStorage too, so the theme is right before the first request returns.
 */

import type { ChatModel } from './types'

export type Theme = 'system' | 'light' | 'dark'
export interface Settings {
  theme: Theme
  density: 'comfortable' | 'compact'
  font_family: 'default' | 'system' | 'serif'
  font_size: 'small' | 'medium' | 'large'
  response_style: 'concise' | 'balanced' | 'detailed'
  number_format: 'full' | 'compact'
  custom_instructions: string
  show_sql: boolean
  stt_language: string
  tts_voice: string | null
  tts_speed: number
  auto_read_aloud: boolean
  live_voice: string | null
  default_profile: string | null
  chat_model: string | null           // the model that answers (null = the default model)
  focus_scope: string | null          // one item of the user's data scope (the default focus)
  alert_email: boolean                 // alerts that list email are emailed to the account's address
  alert_chat_webhook: string | null    // masked by the server ("https://host/…abcd"); send a new URL to replace it
  quiet_hours_start: number | null     // local hours: email / chat alerts are held until quiet_hours_end
  quiet_hours_end: number | null
}
export interface SettingsOptions {
  tts_voices: string[]; default_tts_voice: string
  live_voices: string[]; default_live_voice: string; live_voice_enabled: boolean
  stt_languages: { code: string; name: string }[]
  scope_unit: string                   // the use case's word for the items of a data scope
  scope_items: { id: string; name: string }[]
  profiles: { profile: string; display_name: string; persona_name: string }[]
  chat_models: ChatModel[]; default_chat_model: string   // models the person can answer with (default first)
  alerts_enabled: boolean; email_available: boolean; email: string | null; webhook_hosts: string[]
}

export const DEFAULTS: Settings = {
  theme: 'system', density: 'comfortable', font_family: 'default', font_size: 'medium', response_style: 'balanced',
  number_format: 'full', custom_instructions: '', show_sql: false, stt_language: 'auto', tts_voice: null, tts_speed: 1,
  auto_read_aloud: false, live_voice: null, default_profile: null, chat_model: null, focus_scope: null,
  alert_email: true, alert_chat_webhook: null, quiet_hours_start: null, quiet_hours_end: null,
}
const LOCAL = 'ric:settings'

async function call<T>(init?: RequestInit): Promise<T> {
  const res = await fetch('/api/me/settings', { credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, ...init })
  if (!res.ok) {
    let detail = res.statusText
    try { const b = await res.json(); detail = typeof b.detail === 'string' ? b.detail : JSON.stringify(b.detail) } catch { /* not json */ }
    throw new Error(detail)
  }
  return res.json()
}

type Listener = (s: Settings) => void

class SettingsStore {
  value: Settings = { ...DEFAULTS, ...this.cached() }
  options: SettingsOptions | null = null
  private listeners = new Set<Listener>()
  private pending: Partial<Settings> = {}
  private timer: number | undefined
  private saving: Promise<void> | null = null
  status: 'idle' | 'saving' | 'saved' | 'error' = 'idle'
  error = ''

  constructor() { this.apply() }

  private cached(): Partial<Settings> {
    try { return JSON.parse(localStorage.getItem(LOCAL) ?? '{}') } catch { return {} }
  }

  subscribe(l: Listener) { this.listeners.add(l); return () => { this.listeners.delete(l) } }
  private emit() { this.apply(); this.listeners.forEach((l) => l(this.value)) }

  /** Appearance -> <html data-theme data-density data-font data-size> (index.css does the rest). */
  apply() {
    const h = document.documentElement
    h.dataset.theme = this.value.theme
    h.dataset.density = this.value.density
    h.dataset.font = this.value.font_family
    h.dataset.size = this.value.font_size
    try { localStorage.setItem(LOCAL, JSON.stringify(this.value)) } catch { /* private mode */ }
    window.dispatchEvent(new Event('ric:theme'))
  }

  async load(): Promise<void> {
    const r = await call<{ settings: Settings; options: SettingsOptions }>()
    this.value = { ...DEFAULTS, ...r.settings, custom_instructions: r.settings.custom_instructions ?? '' }
    this.options = r.options
    this.emit()
  }

  /** Change settings now (the UI follows at once) and save them shortly after (several changes, one request). */
  set(patch: Partial<Settings>) {
    this.value = { ...this.value, ...patch }
    this.pending = { ...this.pending, ...patch }
    this.status = 'saving'
    this.emit()
    clearTimeout(this.timer)
    this.timer = window.setTimeout(() => this.flush(), 500)
  }

  async flush(): Promise<void> {
    if (this.saving) await this.saving
    const body = this.pending
    this.pending = {}
    if (!Object.keys(body).length) return
    this.saving = call<{ settings: Settings }>({ method: 'PUT', body: JSON.stringify(body) })
      .then((r) => { this.value = { ...this.value, ...r.settings, custom_instructions: r.settings.custom_instructions ?? '' }; this.status = 'saved'; this.error = '' })
      .catch((e: Error) => { this.status = 'error'; this.error = e.message })
      .finally(() => { this.saving = null; this.emit() })
    await this.saving
  }

  /** Sign-out: back to the defaults (the next person on this browser gets their own settings). */
  reset() { this.value = { ...DEFAULTS }; this.options = null; this.status = 'idle'; this.emit() }
}

export const settingsStore = new SettingsStore()

export function useSettings(): Settings {
  const [s, setS] = useState(settingsStore.value)
  useEffect(() => settingsStore.subscribe((v) => setS({ ...v })), [])
  return s
}

/** Whether the app is showing dark colours now (the setting, or the system's when the setting is "system"). */
export function isDark(): boolean {
  const t = document.documentElement.dataset.theme
  return t === 'dark' || (t !== 'light' && window.matchMedia('(prefers-color-scheme: dark)').matches)
}
