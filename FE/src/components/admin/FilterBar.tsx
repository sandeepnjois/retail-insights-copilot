/*
 * The filter row above admin tabs: time range, user, persona and, on the traces tab, which turns to show.
 */
import type { AccountRow, AdminFilters, TurnOnly } from '../../types'
import { PRESETS, presetOf, rangeFor } from './format'

const SHOW: { id: TurnOnly; label: string }[] = [
  { id: '', label: 'All turns' }, { id: 'errors', label: 'Failed' }, { id: 'tool_errors', label: 'With tool errors' },
  { id: 'negative', label: 'Rated 👎' }, { id: 'traced', label: 'Traced only' },
]

/** One row of filters above the content: time range, user, persona (and, on the traces tab, which turns). */
export function FilterBar({ value, onChange, users, showOnly }: {
  value: AdminFilters; onChange: (f: AdminFilters) => void; users: AccountRow[]; showOnly: boolean
}) {
  const preset = presetOf(value.from, value.to)
  const personas = [...new Map(users.filter((u) => u.persona_code).map((u) => [u.persona_code!, u.persona_name ?? ''])).entries()]
  const set = (p: Partial<AdminFilters>) => onChange({ ...value, ...p })
  return (
    <div className="filter-bar" role="search">
      <div className="seg" role="group" aria-label="Time range">
        {PRESETS.map((p) => (
          <button key={p.id} type="button" className={preset === p.id ? 'on' : ''} aria-pressed={preset === p.id}
                  onClick={() => set(rangeFor(p.id))}>{p.label}</button>
        ))}
      </div>
      <label className="field">
        <span>From</span>
        <input type="date" value={value.from} max={value.to || undefined} onChange={(e) => set({ from: e.target.value })} />
      </label>
      <label className="field">
        <span>To</span>
        <input type="date" value={value.to} min={value.from || undefined} onChange={(e) => set({ to: e.target.value })} />
      </label>
      <label className="field">
        <span>User</span>
        <select value={value.user} onChange={(e) => set({ user: e.target.value })}>
          <option value="">All users</option>
          {users.map((u) => <option key={u.username} value={u.username}>{u.display_name}</option>)}
        </select>
      </label>
      <label className="field">
        <span>Persona</span>
        <select value={value.persona} onChange={(e) => set({ persona: e.target.value })}>
          <option value="">All personas</option>
          {personas.map(([code, name]) => <option key={code} value={code}>{name}</option>)}
        </select>
      </label>
      {showOnly && (
        <label className="field">
          <span>Show</span>
          <select value={value.only} onChange={(e) => set({ only: e.target.value as TurnOnly })}>
            {SHOW.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
          </select>
        </label>
      )}
      {(value.user || value.persona || value.only) && (
        <button type="button" className="link-btn" onClick={() => set({ user: '', persona: '', only: '' })}>Clear</button>
      )}
    </div>
  )
}
