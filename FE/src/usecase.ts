/**
 * The use-case pack's face in the web app (GET /api/usecase): product and organisation names, the pack's words for
 * its scope unit, period and knowledge base, labels, theme and persona order. Loaded once before the app renders
 * (main.tsx); the components read `uc` and never name a domain themselves.
 */
import type { ScopeItem } from './types'

export interface UseCaseUI {
  app_name: string
  organization: string
  period_label?: string               // what the welcome KPI tiles cover, e.g. a quarter
  composer_placeholder?: string
  disclaimer?: string
  welcome?: string                    // `{scope}` = the user's data scope
  picker_note?: string
  signup_note?: string
  acronyms?: string[]
  theme?: { accent?: string; accent_dark?: string }
  currency?: string                   // ISO code for money amounts (default USD)
  words: { unit: string; units: string; group: string; period: string; periods: string; knowledge: string; knowledge_short: string }
  reference_regex: string             // how answers name a knowledge document (shown as an italic reference)
  personas: string[]                  // persona codes in the pack's order (colour tones)
  agents: Record<string, string>      // agent key -> display name (the pack's agent cards)
}

const DEFAULTS: UseCaseUI = {
  app_name: 'Insights Copilot', organization: '',
  words: { unit: 'item', units: 'items', group: 'group', period: 'period', periods: 'periods',
           knowledge: 'knowledge documents', knowledge_short: 'document' },
  reference_regex: '', personas: [], agents: {},
}

export let uc: UseCaseUI = DEFAULTS

export async function loadUseCase(): Promise<void> {
  try {
    const res = await fetch('/api/usecase')
    if (res.ok) {
      const data = await res.json()
      uc = { ...DEFAULTS, ...data, words: { ...DEFAULTS.words, ...(data.words ?? {}) } }
    }
  } catch { /* the app shows its own error when the API is down */ }
  document.title = uc.app_name
  applyTheme()
}

/** The pack's brand colour, for light and dark mode (index.css keeps the platform's defaults). */
function applyTheme() {
  const t = uc.theme ?? {}
  if (!t.accent && !t.accent_dark) return
  const css = [
    t.accent && `:root { --accent: ${t.accent}; }`,
    t.accent_dark && `:root[data-theme="dark"] { --accent: ${t.accent_dark}; }`,
    t.accent_dark && `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --accent: ${t.accent_dark}; } }`,
  ].filter(Boolean).join('\n')
  const el = document.createElement('style')
  el.dataset.usecase = 'theme'
  el.textContent = css
  document.head.appendChild(el)
}

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

/** Words, capitalised on request: w('units', true) -> "Sites". */
export const w = (key: keyof UseCaseUI['words'], capital = false) => (capital ? cap(uc.words[key]) : uc.words[key])

/** "N units" with the right word for one or several. */
export const count = (n: number) => `${n} ${n === 1 ? uc.words.unit : uc.words.units}`

/** A user's data scope in a line: one unit by id and name, several by their group (or their count). */
export function scopeText(items: ScopeItem[], withGroupWord = true): string {
  if (!items.length) return 'no data'
  if (items.length === 1) return `${items[0].id} ${items[0].name}`.trim()
  const g = items[0].group_name
  const sameGroup = g && items.every((i) => i.group_name === g)
  return sameGroup ? `${g}${withGroupWord ? ` ${uc.words.group}` : ''} · ${count(items.length)}` : count(items.length)
}

/** Colour tone of a persona: its position in the pack's persona list (four tones, then they repeat). */
export const personaTone = (code: string | null | undefined) =>
  `p-tone-${Math.max(0, uc.personas.indexOf(code ?? '')) % 4}`

/** The pack's knowledge-reference pattern as a RegExp source (empty: no reference styling). */
export const referenceSource = () => uc.reference_regex

/** Display name of an agent (the pack's card name, else the key in words). */
export const agentName = (key: string, fallback?: string) =>
  uc.agents[key] ?? fallback ?? cap(key.replace(/_/g, ' '))

/** Fill `{scope}` (and the pack words) in a pack text. */
export const fill = (text: string, vars: Record<string, string> = {}) =>
  text.replace(/\{(\w+)\}/g, (m, k) => vars[k] ?? (k in uc.words ? uc.words[k as keyof UseCaseUI['words']] : m))

/** A money amount in the pack's currency (ui.currency, an ISO code; default USD). */
export const money = (v: number) =>
  new Intl.NumberFormat(undefined, { style: 'currency', currency: uc.currency ?? 'USD', maximumFractionDigits: 0 }).format(v)

/** The pack currency's symbol ("$", "€", ...). */
export const currencySymbol = () =>
  new Intl.NumberFormat(undefined, { style: 'currency', currency: uc.currency ?? 'USD' })
    .formatToParts(0).find((x) => x.type === 'currency')?.value ?? ''
