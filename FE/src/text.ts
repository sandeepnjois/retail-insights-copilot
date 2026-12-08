// Small wording helpers shared by the chat's components: counts with the right plural, and knowledge-document
// sources named by their title (the document id stays available on hover).
import type { CitationBlock } from './types'

/** "1 row", "3 rows". */
export const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`

/** A document passage's title with the document's title in place of its id: "<doc id> Section 5.2 <heading>" ->
 *  "<document title>, Section 5.2 <heading>". */
export function sourceTitle(c: CitationBlock): string {
  const t = (c.title ?? (c.source ? `${c.source} Section ${c.section}` : '')).replace(/§\s?/g, 'Section ')
  if (c.doc_id && c.doc_title && t.startsWith(c.doc_id)) return `${c.doc_title},${t.slice(c.doc_id.length)}`.replace(/,\s*$/, '')
  return t
}

/** A passage's place in its document without the document id: "<doc id> › 5. Procedure › 5.2 ..." -> "5. Procedure
 *  › 5.2 ...". */
export function sourcePath(c: CitationBlock): string {
  const parts = (c.heading_path ?? '').split(' › ')
  return c.doc_id && parts[0] === c.doc_id ? parts.slice(1).join(' › ') : c.heading_path ?? ''
}
