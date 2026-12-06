// Small wording helpers shared by the chat's components: counts with the right plural, and knowledge-document
// sources named by their title (the document id stays available on hover).
import type { CitationBlock } from './types'

/** "1 row", "3 rows". */
export const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`

/** A document passage's title with the document's title in place of its id: "SOP-SM-001 Section 5.2 Gap scans" ->
 *  "Inventory Replenishment & Out-of-Stock Recovery, Section 5.2 Gap scans". */
export function sourceTitle(c: CitationBlock): string {
  const t = (c.title ?? (c.source ? `${c.source} Section ${c.section}` : '')).replace(/§\s?/g, 'Section ')
  if (c.sop_id && c.sop_title && t.startsWith(c.sop_id)) return `${c.sop_title},${t.slice(c.sop_id.length)}`.replace(/,\s*$/, '')
  return t
}

/** A passage's place in its document without the document id: "SOP-SM-001 › 5. Procedure › 5.2 ..." -> "5. Procedure
 *  › 5.2 ...". */
export function sourcePath(c: CitationBlock): string {
  const parts = (c.heading_path ?? '').split(' › ')
  return c.sop_id && parts[0] === c.sop_id ? parts.slice(1).join(' › ') : c.heading_path ?? ''
}
