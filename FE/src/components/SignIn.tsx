import { useEffect, useState } from 'react'
import { ApiError, authApi } from '../api'
import type { AuthOptions, Whoami } from '../types'
import { uc } from '../usecase'

const browserTz = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone } catch { return '' } }

/** Sign in with email + password, or create an account with the invite code. */
export function SignIn({ onSignedIn }: { onSignedIn: (who: Whoami) => void }) {
  const [mode, setMode] = useState<'login' | 'signup'>('login')
  const [opts, setOpts] = useState<AuthOptions | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [f, setF] = useState({ login: '', password: '', display_name: '', email: '', invite_code: '' })
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF((v) => ({ ...v, [k]: e.target.value }))

  useEffect(() => { authApi.options().then(setOpts).catch(() => setOpts(null)) }, [])

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setError(null)
    try {
      onSignedIn(mode === 'login'
        ? await authApi.login(f.login, f.password)
        : await authApi.signup({ display_name: f.display_name, email: f.email, password: f.password,
                                 invite_code: f.invite_code, timezone: browserTz() }))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Something went wrong. Try again.')
    } finally { setBusy(false) }
  }

  const credits = opts ? `${opts.credits_per_day} credits a day` : ''
  return (
    <div className="landing">
      <div className="landing-inner auth-inner">
        <header className="landing-head">
          <span className="logo big">◆</span>
          <span className="landing-brand">{uc.app_name}</span>
        </header>
        <form className="auth-card" onSubmit={submit}>
          <div className="seg auth-seg" role="tablist">
            <button type="button" role="tab" aria-selected={mode === 'login'} className={mode === 'login' ? 'on' : ''}
                    onClick={() => { setMode('login'); setError(null) }}>Sign in</button>
            <button type="button" role="tab" aria-selected={mode === 'signup'} className={mode === 'signup' ? 'on' : ''}
                    onClick={() => { setMode('signup'); setError(null) }}>Create account</button>
          </div>

          {mode === 'login' ? (
            <>
              <label className="field">Email or username
                <input type="text" autoComplete="username" autoCapitalize="none" spellCheck={false} required autoFocus
                       value={f.login} onChange={set('login')} />
              </label>
              <label className="field">Password
                <input type="password" autoComplete="current-password" required value={f.password} onChange={set('password')} />
              </label>
            </>
          ) : opts && !opts.signup_open ? (
            <p className="muted auth-note">Sign-up is closed. Ask the person who shared this link to add you.</p>
          ) : (
            <>
              <label className="field">Full name
                <input type="text" autoComplete="name" required autoFocus value={f.display_name} onChange={set('display_name')} />
              </label>
              <label className="field">Email
                <input type="email" autoComplete="email" required value={f.email} onChange={set('email')} />
              </label>
              <label className="field">Password <span className="muted">(at least 8 characters)</span>
                <input type="password" autoComplete="new-password" required minLength={8} value={f.password} onChange={set('password')} />
              </label>
              <label className="field">Invite code
                <input type="text" autoComplete="off" required value={f.invite_code} onChange={set('invite_code')} />
              </label>
            </>
          )}

          {error && <div className="error-text auth-error" role="alert">{error}</div>}
          {!(mode === 'signup' && opts && !opts.signup_open) && (
            <button type="submit" className="btn primary auth-submit"
                    disabled={busy}>
              {busy ? <span className="spinner light" /> : mode === 'login' ? 'Sign in' : 'Create account'}
            </button>
          )}
          {credits && <p className="muted small auth-note">
            {mode === 'signup' ? (uc.signup_note ? `${uc.signup_note} ` : 'After signing up you can try any role. ') : ''}
            Every account gets {credits}; they refill at midnight.</p>}
        </form>
      </div>
    </div>
  )
}
