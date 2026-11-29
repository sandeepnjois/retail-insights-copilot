import { useEffect, useState } from 'react'
import { ApiError, authApi } from '../api'
import type { Profile, Whoami } from '../types'

const initials = (name: string) => name.split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase()

/** After sign-in: one tile per profile (a demo persona with its stores). Picking one opens the copilot as that
 *  role, in the person's own private workspace; they can switch any time. Admins can go back to governance. */
export function ProfilePicker({ who, onPicked, onSignOut, onAdmin }: {
  who: Whoami; onPicked: (who: Whoami) => void; onSignOut: () => void; onAdmin?: () => void
}) {
  const [profiles, setProfiles] = useState<Profile[] | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => { authApi.profiles().then(setProfiles).catch((e) => setError(e.message)) }, [])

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
          <span className="landing-brand">Retail Insights Copilot</span>
          <span className="picker-who">
            <span className="muted small">Signed in as <strong>{who.display_name}</strong></span>
            {onAdmin && <button type="button" className="btn" onClick={onAdmin}>Back to admin</button>}
            <button type="button" className="btn" onClick={onSignOut}>Sign out</button>
          </span>
        </header>
        <h1 className="landing-title">Choose a role to try</h1>
        <p className="muted picker-sub">Each role sees its own stores' data and SOPs. Your chats stay private to you,
          and you can switch roles at any time.</p>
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
                <span className="tile-scope">{p.persona_description}</span>
                <span className="tile-scope tile-as">as {p.display_name}</span>
              </button>
            )
          })}
        </div>
      </div>
    </div>
  )
}
