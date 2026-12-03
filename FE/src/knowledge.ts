import type { CitationBlock } from './types'

/** A knowledge-document section (S#). Older saved answers may carry another kind name, but S is always knowledge. */
export const isKnowledge = (c: Pick<CitationBlock, 'kind' | 'id' | 'source'>) =>
  c.kind === 'knowledge' || (!!c.id && c.id[0] === 'S') || (!c.kind && !!c.source)

/** The document a knowledge citation points at: its id, else the first word of its title (older answers). */
export const docIdOf = (c: CitationBlock) => c.doc_id ?? c.source ?? (isKnowledge(c) ? c.title?.split(' ')[0] : undefined)
