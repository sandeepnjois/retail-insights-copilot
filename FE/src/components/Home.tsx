/*
 * The public home page: what the copilot is and how a turn works, shown before sign-in (and from the role tiles).
 * The wording describes the platform's own behaviour, so it holds for every use case.
 */
import type { About, AuthOptions } from '../types'

const initials = (name: string) => name.split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase()

/** How a turn works, the same for every use case (the platform's own behaviour, no domain words). */
const STEPS = [
  { title: 'Pick a role', text: 'Each role sees only the data it is responsible for. Switch roles at any time.' },
  { title: 'Ask in plain language', text: 'Type or talk. Name a period the way you think of it, and attach your own files when they help.' },
  { title: 'Get an answer you can check', text: 'Every figure and passage is cited, with charts and tables, suggested follow-ups and reports to download.' },
]

/** The home page: what the copilot is and how it helps, before someone signs in (or from the role tiles, via
 *  "About"). Everything specific comes from GET /api/about, which reads the use-case profile and persona seed. */
export function Home({ about, options, signedInAs, onSignIn, onSignUp, onStart, onSignOut }: {
  about: About
  options: AuthOptions | null
  signedInAs?: string                  // signed in: the header offers "Choose a role" instead of sign-in
  onSignIn?: () => void
  onSignUp?: () => void
  onStart?: () => void                 // signed in: back to the role tiles
  onSignOut?: () => void
}) {
  const uc = about.usecase
  const name = uc.name || 'Copilot'
  const knowledge = about.knowledge_name ? ` and ${about.knowledge_name}` : ''
  const summary = about.summary
    || `An AI copilot${uc.domain ? ` for ${uc.domain}` : ''}. Ask questions in plain language and get answers grounded in your data${knowledge}, with every source cited.`
  const canSignUp = !options || options.signup_open
  const facts = [
    uc.organization && `Data: ${uc.organization}${uc.description ? `, ${uc.description}` : ''}`,
    uc.data_period && `Period: ${uc.data_period}`,
    options && `${options.credits_per_day} free credits a day for every account, refilled at midnight`,
  ].filter(Boolean) as string[]

  const cta = signedInAs ? (
    <button type="button" className="btn primary home-cta" onClick={onStart}>Choose a role</button>
  ) : (
    <>
      {canSignUp && <button type="button" className="btn primary home-cta" onClick={onSignUp}>Create an account</button>}
      <button type="button" className={`btn home-cta ${canSignUp ? '' : 'primary'}`} onClick={onSignIn}>Sign in</button>
    </>
  )

  return (
    <div className="landing home">
      <div className="home-inner">
        <header className="landing-head home-head">
          <span className="logo big">◆</span>
          <span className="landing-brand">{name}</span>
          <span className="picker-who">
            {signedInAs ? (
              <>
                <span className="muted small">Signed in as <strong>{signedInAs}</strong></span>
                <button type="button" className="btn btn-sm" onClick={onSignOut}>Sign out</button>
              </>
            ) : (
              <>
                <button type="button" className="btn btn-sm home-link" onClick={onSignIn}>Sign in</button>
                {canSignUp && <button type="button" className="btn btn-sm primary" onClick={onSignUp}>Create account</button>}
              </>
            )}
          </span>
        </header>

        <section className="home-hero">
          {uc.label && <span className="home-eyebrow">{uc.label}</span>}
          <h1 className="home-title">{about.headline || name}</h1>
          <p className="home-summary">{summary}</p>
          <div className="home-actions">{cta}</div>
        </section>

        {about.benefits.length > 0 && (
          <section className="home-section" aria-labelledby="home-benefits">
            <h2 id="home-benefits" className="home-h2">How it helps</h2>
            <div className="home-grid">
              {about.benefits.map((b) => (
                <div key={b.title} className="home-card">
                  <h3 className="home-card-title">{b.title}</h3>
                  {b.text && <p className="home-card-text">{b.text}</p>}
                </div>
              ))}
            </div>
          </section>
        )}

        <section className="home-section" aria-labelledby="home-steps">
          <h2 id="home-steps" className="home-h2">How it works</h2>
          <ol className="home-steps">
            {STEPS.map((s, i) => (
              <li key={s.title} className="home-step">
                <span className="home-step-n" aria-hidden="true">{i + 1}</span>
                <span>
                  <span className="home-card-title">{s.title}</span>
                  <span className="home-card-text">{s.text}</span>
                </span>
              </li>
            ))}
          </ol>
        </section>

        {about.capabilities.length > 0 && (
          <section className="home-section" aria-labelledby="home-ask">
            <h2 id="home-ask" className="home-h2">What you can ask</h2>
            <div className="home-grid home-grid-ask">
              {about.capabilities.map((c) => (
                <div key={c.key} className="home-card">
                  <h3 className="home-card-title">{c.name}</h3>
                  <p className="home-card-text">{c.description}</p>
                  {c.example && <p className="home-example">“{c.example}”</p>}
                </div>
              ))}
            </div>
          </section>
        )}

        {about.roles.length > 0 && (
          <section className="home-section" aria-labelledby="home-roles">
            <h2 id="home-roles" className="home-h2">Who it's for</h2>
            <div className="home-roles">
              {about.roles.map((r) => (
                <div key={r.name} className="home-role">
                  <span className="home-role-avatar" aria-hidden="true">{initials(r.name)}</span>
                  <span>
                    <span className="home-card-title">{r.name}</span>
                    <span className="home-card-text">{r.description}</span>
                  </span>
                </div>
              ))}
            </div>
          </section>
        )}

        <section className="home-closing">
          <h2 className="home-h2">{signedInAs ? 'Ready when you are' : 'Try it now'}</h2>
          <div className="home-actions">{cta}</div>
          {facts.length > 0 && <ul className="home-facts muted small">{facts.map((f) => <li key={f}>{f}</li>)}</ul>}
        </section>
      </div>
    </div>
  )
}
