/*
 * After sign-in: one tile per profile (a persona with its data scope) and the use-case picker; picking a profile
 * opens the copilot as that person.
 */
import { useEffect, useRef, useState } from 'react'
import { ApiError, api, authApi } from '../api'
import type { Profile, UseCase, Whoami } from '../types'
import { CheckIcon } from './Icons'

const initials = (name: string) => name.split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase()

/** After sign-in: one tile per profile (a demo persona with its stores). Picking one opens the copilot as that
 *  role, in the person's own private workspace; they can switch any time. Admins also get an admin tile, set apart
 *  below the roles, that goes back to the admin screens. */
export function ProfilePicker({ who, onPicked, onSignOut, onAdmin, onAbout }: {
  who: Whoami; onPicked: (who: Whoami) => void; onSignOut: () => void; onAdmin?: () => void
  onAbout?: () => void                 // the home page: what the copilot is and how it helps
}) {
  const [profiles, setProfiles] = useState<Profile[] | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [usecases, setUsecases] = useState<UseCase[]>([])
  const [ucKey, setUcKey] = useState<string>('')
  useEffect(() => { authApi.profiles().then(setProfiles).catch((e) => setError(e.message)) }, [])
  useEffect(() => {
    api.usecases().then((l) => { setUsecases(l); setUcKey(l.find((u) => u.active)?.key ?? l[0]?.key ?? '') })
      .catch(() => setUsecases([]))
  }, [])
  const uc = usecases.find((u) => u.key === ucKey)

  const pick = async (p: Profile) => {
    setBusy(p.profile); setError(null)
    try { onPicked(await authApi.useProfile(p.profile)) }
    catch (e) { setError(e instanceof ApiError ? e.message : 'Could not open that profile.'); setBusy(null) }
  }

  return (
    <div className="landing">
      <div className="landing-inner">
        <header className="landing-head picker-head">
          <span className="logo big">◆</span>
          <span className="landing-brand">{uc?.name ?? 'Copilot'}</span>
          <span className="picker-who">
            <span className="muted small">Signed in as <strong>{who.display_name}</strong></span>
            {onAbout && <button type="button" className="btn btn-sm" onClick={onAbout}>About</button>}
            <button type="button" className="btn btn-sm" onClick={onSignOut}>Sign out</button>
          </span>
        </header>
        {usecases.length > 0 && (
          <div className="usecase-row">
            <span className="usecase-label" id="usecase-label">Use case</span>
            <UseCasePicker list={usecases} value={ucKey} onChange={setUcKey} />
            {uc && (uc.organization || uc.description) && (
              <span className="usecase-desc muted" title={uc.data_period || undefined}>
                {[uc.organization, uc.description].filter(Boolean).join(', ')}
              </span>
            )}
          </div>
        )}
        <h1 className="landing-title">Choose a role to try</h1>
        {error && <div className="error-text" role="alert">{error}</div>}
        {!profiles && !error && <div className="muted">Loading…</div>}
        <div className="tiles">
          {profiles?.map((p) => {
            const isDm = p.data_scope_level === 'DISTRICT'
            const scope = isDm
              ? `${p.store_details[0]?.district_name ?? p.district_id} district · ${p.stores.length} stores`
              : p.store_details.map((s) => `${s.store_id} ${s.store_name}`).join(', ')
            return (
              <button key={p.profile} type="button" className={`persona-tile ${isDm ? 'tile-dm' : 'tile-sm'}`}
                      disabled={!!busy} onClick={() => pick(p)} aria-busy={busy === p.profile}>
                <span className="tile-avatar">{busy === p.profile ? <span className="spinner" /> : initials(p.display_name)}</span>
                <span className="tile-role">{p.persona_name}</span>
                <span className="tile-name">{scope}</span>
                <span className="tile-scope tile-as">as {p.display_name}</span>
              </button>
            )
          })}
        </div>
        {onAdmin && profiles && (
          <>
            <div className="tiles-divider" role="separator"><span>Administration</span></div>
            <div className="tiles">
              <button type="button" className="persona-tile tile-admin" disabled={!!busy} onClick={onAdmin}>
                <span className="tile-avatar">{initials(who.display_name)}</span>
                <span className="tile-role">Admin</span>
                <span className="tile-name">Admin console</span>
                <span className="tile-scope tile-as">as {who.display_name}</span>
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

/** A standard dropdown: a button showing the chosen use case, opening a list below it. */
function UseCasePicker({ list, value, onChange }: { list: UseCase[]; value: string; onChange: (key: string) => void }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const current = list.find((u) => u.key === value)
  useEffect(() => {
    if (!open) return
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', away)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc) }
  }, [open])
  return (
    <div className="uc-select" ref={box}>
      <button type="button" className="uc-trigger" aria-haspopup="listbox" aria-expanded={open}
              aria-labelledby="usecase-label" onClick={() => setOpen((o) => !o)}>
        <span>{current?.label ?? 'Choose'}</span>
        <svg className="uc-chevron" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
             strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
      </button>
      {open && (
        <ul className="uc-menu" role="listbox" aria-labelledby="usecase-label">
          {list.map((u) => (
            <li key={u.key} role="option" aria-selected={u.key === value}>
              <button type="button" onClick={() => { onChange(u.key); setOpen(false) }}>
                <span className="uc-option">
                  <span className="uc-option-label">{u.label}</span>
                  {(u.organization || u.data_period) && (
                    <span className="uc-option-meta muted">{[u.organization, u.data_period].filter(Boolean).join(' · ')}</span>
                  )}
                </span>
                {u.key === value && <CheckIcon size={15} className="uc-check" />}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
