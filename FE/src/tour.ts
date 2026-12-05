import type { Me } from './types'

/** Whether the person has seen (or dismissed) the guided tour in this role: browser storage, per user and persona. */
export const tourSeenKey = (me: Me) => `ric.tour.seen.${me.username}.${me.default_persona}`
