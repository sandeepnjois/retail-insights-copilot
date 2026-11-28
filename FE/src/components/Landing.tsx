import type { DevUser } from '../types'

const initials = (name: string) => name.split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase()

/** Profile picker: one tile per persona; selecting a tile signs in directly. */
export function Landing({ users, onEnter }: { users: DevUser[]; onEnter: (username: string) => void }) {
  return (
    <div className="landing">
      <div className="landing-inner">
        <header className="landing-head">
          <span className="logo big">◆</span>
          <span className="landing-brand">Retail Insights Copilot</span>
        </header>
        <h1 className="landing-title">Select profile</h1>
        <div className="tiles">
          {users.map((u) => {
            const isDm = u.data_scope_level === 'DISTRICT'
            const scope = isDm ? `Puget Sound District · ${u.stores.length} stores`
              : u.store_details.map((s) => `${s.store_id} ${s.store_name}`).join(', ')
            return (
              <button key={u.username} type="button" className={`persona-tile ${isDm ? 'tile-dm' : 'tile-sm'}`}
                      onClick={() => onEnter(u.username)}>
                <span className="tile-avatar">{initials(u.display_name)}</span>
                <span className="tile-name">{u.display_name}</span>
                <span className="tile-role">{u.persona_name}</span>
                <span className="tile-scope">{scope}</span>
              </button>
            )
          })}
        </div>
      </div>
    </div>
  )
}
