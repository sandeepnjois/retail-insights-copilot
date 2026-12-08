/*
 * Sign in with Google or email and password, or create an account with the invite code; shows why a Google sign-in
 * came back without signing in.
 */
import { useEffect, useState } from 'react'
import { ApiError, authApi } from '../api'
import type { AuthOptions, Whoami } from '../types'
import { uc } from '../usecase'

const browserTz = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone } catch { return '' } }

/** Why a Google sign-in came back without signing in (the API redirects to #/signin?error=<code>). */
const GOOGLE_ERRORS: Record<string, string> = {
  needs_invite: "There's no account for that Google address yet. Enter the invite code, then continue with Google.",
  cancelled: 'Google sign-in was cancelled.',
  expired: 'That sign-in took too long or started in another browser. Try again.',
  unverified: "Google hasn't verified that email address, so it can't be used here.",
  inactive: 'This account is switched off. Ask the person who shared this link.',
  failed: "Google sign-in didn't work. Try again.",
}

/** The error code a Google sign-in came back with, if any (the address is cleared once it is shown). */
const readGoogleError = (): string | null => location.hash.match(/^#\/signin\?error=([a-z_]+)/)?.[1] ?? null

function GoogleLogo() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  )
}

/** Sign in with Google or email + password, or create an account with the invite code (by either route). */
export function SignIn({ onSignedIn, initialMode = 'login', brand, onBack }: {
  onSignedIn: (who: Whoami) => void
  initialMode?: 'login' | 'signup'
  brand?: string                       // the assistant's name, from the use-case profile
  onBack?: () => void                  // back to the home page
}) {
  const [googleError] = useState(readGoogleError)
  const [mode, setMode] = useState<'login' | 'signup'>(googleError === 'needs_invite' ? 'signup' : initialMode)
  const [opts, setOpts] = useState<AuthOptions | null>(null)
  const [busy, setBusy] = useState<'form' | 'google' | null>(null)
  const [error, setError] = useState<string | null>(
    googleError ? GOOGLE_ERRORS[googleError] ?? GOOGLE_ERRORS.failed : null)
  const [f, setF] = useState({ login: '', password: '', display_name: '', email: '', invite_code: '' })
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF((v) => ({ ...v, [k]: e.target.value }))

  useEffect(() => { authApi.options().then(setOpts).catch(() => setOpts(null)) }, [])
  useEffect(() => { if (googleError) history.replaceState(null, '', location.pathname) }, [googleError])
  const google = !!opts?.google_origins.includes(location.origin)
  const closed = mode === 'signup' && !!opts && !opts.signup_open

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy('form'); setError(null)
    try {
      onSignedIn(mode === 'login'
        ? await authApi.login(f.login, f.password)
        : await authApi.signup({ display_name: f.display_name, email: f.email, password: f.password,
                                 invite_code: f.invite_code, timezone: browserTz() }))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Something went wrong. Try again.')
    } finally { setBusy(null) }
  }

  // Off to Google's consent page; it comes back to the API, which signs in and returns to the app
  const continueWithGoogle = async () => {
    if (mode === 'signup' && !f.invite_code.trim()) { setError('Enter the invite code first, then continue with Google.'); return }
    setBusy('google'); setError(null)
    try {
      const { url } = await authApi.googleStart({ origin: location.origin, timezone: browserTz(),
                                                  invite_code: mode === 'signup' ? f.invite_code : '' })
      location.assign(url)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Something went wrong. Try again.')
      setBusy(null)
    }
  }

  const switchTo = (m: 'login' | 'signup') => { setMode(m); setError(null) }
  const googleButton = google && !closed && (
    <>
      <button type="button" className="btn auth-google" disabled={!!busy} onClick={continueWithGoogle}>
        {busy === 'google' ? <span className="spinner" /> : <><GoogleLogo /> Continue with Google</>}
      </button>
      <div className="auth-or" role="separator"><span>{mode === 'signup' ? 'or sign up with email' : 'or'}</span></div>
    </>
  )
  const credits = opts ? `${opts.credits_per_day} credits a day` : ''
  return (
    <div className="landing">
      <div className="landing-inner auth-inner">
        <header className="landing-head">
          <span className="logo big">◆</span>
          <span className="landing-brand">{brand || uc.app_name}</span>
        </header>
        <form className="auth-card" onSubmit={submit}>
          <div className="seg auth-seg" role="tablist">
            <button type="button" role="tab" aria-selected={mode === 'login'} className={mode === 'login' ? 'on' : ''}
                    onClick={() => switchTo('login')}>Sign in</button>
            <button type="button" role="tab" aria-selected={mode === 'signup'} className={mode === 'signup' ? 'on' : ''}
                    onClick={() => switchTo('signup')}>Create account</button>
          </div>

          {mode === 'login' ? (
            <>
              {googleButton}
              <label className="field">Email or username
                <input type="text" autoComplete="username" autoCapitalize="none" spellCheck={false} required
                       autoFocus={!google} value={f.login} onChange={set('login')} />
              </label>
              <label className="field">Password
                <input type="password" autoComplete="current-password" required value={f.password} onChange={set('password')} />
              </label>
            </>
          ) : closed ? (
            <p className="muted auth-note">Sign-up is closed. Ask the person who shared this link to add you.</p>
          ) : (
            <>
              <label className="field">Invite code
                <input type="text" autoComplete="off" required autoFocus value={f.invite_code} onChange={set('invite_code')} />
              </label>
              {googleButton}
              <label className="field">Full name
                <input type="text" autoComplete="name" required value={f.display_name} onChange={set('display_name')} />
              </label>
              <label className="field">Email
                <input type="email" autoComplete="email" required value={f.email} onChange={set('email')} />
              </label>
              <label className="field">Password <span className="muted">(at least 8 characters)</span>
                <input type="password" autoComplete="new-password" required minLength={8} value={f.password} onChange={set('password')} />
              </label>
            </>
          )}

          {error && <div className="error-text auth-error" role="alert">{error}</div>}
          {!closed && (
            <button type="submit" className="btn primary auth-submit" disabled={!!busy}>
              {busy === 'form' ? <span className="spinner light" /> : mode === 'login' ? 'Sign in' : 'Create account'}
            </button>
          )}
          {credits && <p className="muted small auth-note">
            {mode === 'signup' ? (uc.signup_note ? `${uc.signup_note} ` : 'After signing up you can try any of the roles. ') : ''}
            Every account gets {credits}; they refill at midnight.</p>}
        </form>
        {onBack && (
          <button type="button" className="auth-back" onClick={onBack}>← What is {brand || 'this'}?</button>
        )}
      </div>
    </div>
  )
}
