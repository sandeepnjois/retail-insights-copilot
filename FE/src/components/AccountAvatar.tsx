/*
 * The signed-in person's avatar: their initials on their role's colour. One component, so the badge in the sidebar
 * (bottom left) and the one next to each question they send are always the same.
 */
import type { Me } from '../types'

const initials = (name: string) => name.split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase()

export function AccountAvatar({ me, className = '' }: { me: Me; className?: string }) {
  const isDm = me.access_level === 'DISTRICT'
  return (
    <span className={`account-avatar ${isDm ? 'dm' : 'sm'} ${className}`.trim()} title={me.display_name}>
      {initials(me.display_name)}
    </span>
  )
}
