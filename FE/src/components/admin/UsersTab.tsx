/*
 * Admin: accounts. Who can sign in, their role and data scope, today's credits; add users, reset passwords, set
 * allowances.
 */
import { useState } from 'react'
import { adminApi, ApiError } from '../../api'
import type { AccountRow } from '../../types'
import { fmtDateTime } from './format'

const VIA: Record<AccountRow['created_via'], string> = { seed: 'Demo profile', signup: 'Signed up', admin: 'Added by admin', profile: 'Workspace', google: 'Signed up with Google' }
const METHOD = { password: 'Password', google: 'Google' } as const
const fmt = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1))

/** Accounts: who can sign in, their role and data, today's credits; add users, reset passwords, set allowances. */
export function UsersTab({ users, onChanged }: { users: AccountRow[]; onChanged: () => void }) {
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<AccountRow | null>(null)

  return (
    <div className="usage">
      <section className="card">
        <header className="card-head">
          <h3>Users</h3>
          <span className="muted small">{users.length} accounts · people sign up with the invite code (SIGNUP_CODE), then try any role</span>
          <button type="button" className="btn primary" onClick={() => setAdding(true)}>Add user</button>
        </header>
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr>
              <th>User</th><th>Role / roles tried</th><th>Data access</th><th className="num">Credits today</th>
              <th>Sign-in</th><th>Last sign-in</th><th>Joined</th><th />
            </tr></thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.username}>
                  <td><strong>{u.display_name}</strong><div className="muted small">{u.email}</div></td>
                  <td>
                    {u.persona_name ?? (u.roles.includes('platform_admin') ? 'Platform admin' : u.profiles_used.length ? '' : '–')}
                    {u.profiles_used.length > 0 && <div className="small muted">Tried: {u.profiles_used.join('; ')}</div>}
                  </td>
                  <td className="small">{u.scope_ids.length ? u.scope_ids.join(', ') : '–'}</td>
                  <td className="num">{u.unlimited ? 'Unlimited' : `${fmt(u.credits_used_today)} / ${fmt(u.credits_limit)}`}</td>
                  <td>{u.can_sign_in ? <span className="status status-ok">{u.sign_in_methods.map((m) => METHOD[m]).join(' · ')}</span>
                                     : <span className="status status-warn">No sign-in</span>}</td>
                  <td className="small">{u.last_login_at ? fmtDateTime(u.last_login_at) : <span className="muted">Never</span>}</td>
                  <td className="small">{VIA[u.created_via]}<div className="muted">{fmtDateTime(u.created_at)}</div></td>
                  <td><button type="button" className="link-btn" onClick={() => setEditing(u)}>Manage</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      {adding && <AddUser onClose={() => setAdding(false)} onDone={() => { setAdding(false); onChanged() }} />}
      {editing && <ManageUser user={editing} onClose={() => setEditing(null)} onDone={() => { setEditing(null); onChanged() }} />}
    </div>
  )
}

function AddUser({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ display_name: '', email: '', password: '' })
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF((v) => ({ ...v, [k]: e.target.value }))
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setError(null)
    try {
      await adminApi.addUser({ display_name: f.display_name, email: f.email, password: f.password, timezone: '' })
      onDone()
    } catch (err) { setError(err instanceof ApiError ? err.message : 'Could not add the user.') } finally { setBusy(false) }
  }
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <form className="modal modal-form" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <h3>Add user</h3>
        <p>They sign in with this email and password (send it to them yourself), then pick any role to try.</p>
        <label className="field">Full name<input required value={f.display_name} onChange={set('display_name')} /></label>
        <label className="field">Email<input type="email" required value={f.email} onChange={set('email')} /></label>
        <label className="field">Temporary password <span className="muted">(at least 8 characters)</span>
          <input type="text" required minLength={8} autoComplete="off" value={f.password} onChange={set('password')} />
        </label>
        {error && <div className="error-text" role="alert">{error}</div>}
        <div className="modal-actions">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn primary" disabled={busy}>Add user</button>
        </div>
      </form>
    </div>
  )
}

function ManageUser({ user, onClose, onDone }: { user: AccountRow; onClose: () => void; onDone: () => void }) {
  const [password, setPassword] = useState('')
  const [limit, setLimit] = useState(String(user.credits_limit))
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null)
    try { await fn(); onDone() } catch (err) { setError(err instanceof ApiError ? err.message : 'That did not work.') }
    finally { setBusy(false) }
  }
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal modal-form" onClick={(e) => e.stopPropagation()}>
        <h3>{user.display_name}</h3>
        <p className="muted small">{user.email} · time zone {user.timezone}</p>
        {!user.unlimited && (
          <form className="inline-form" onSubmit={(e) => { e.preventDefault(); run(() => adminApi.setCreditLimit(user.username, Number(limit))) }}>
            <label className="field">Daily credits
              <input type="number" min={0} step={0.5} required value={limit} onChange={(e) => setLimit(e.target.value)} />
            </label>
            <button type="submit" className="btn" disabled={busy}>Save</button>
            <button type="button" className="link-btn" disabled={busy}
                    onClick={() => run(() => adminApi.setCreditLimit(user.username, null))}>Use default</button>
          </form>
        )}
        <form className="inline-form" onSubmit={(e) => { e.preventDefault(); run(() => adminApi.setPassword(user.username, password)) }}>
          <label className="field">New password <span className="muted">(signs them out)</span>
            <input type="text" required minLength={8} autoComplete="off" value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          <button type="submit" className="btn" disabled={busy}>Set password</button>
        </form>
        {error && <div className="error-text" role="alert">{error}</div>}
        <div className="modal-actions"><button type="button" className="btn" onClick={onClose}>Close</button></div>
      </div>
    </div>
  )
}
