/** The guided-tour prompt ("New here? Take a quick tour") is offered on a person's first few role entries, counted
 *  per account on the server (whoami.tour), and never again once they take the tour. These keys only stop one role
 *  entry from counting twice (a refresh, a second render) in this browser session. */
export const tourEntryKey = (entry: string) => `ric.tour.entry.${entry}`

/** Earlier versions remembered a seen tour in this browser only (per role); count that as taken. */
export const legacyTourSeen = (account: string) =>
  Object.keys(localStorage).some((k) => k.startsWith(`ric.tour.seen.${account}.`) || k.startsWith(`ric.tour.seen.${account}~`))
