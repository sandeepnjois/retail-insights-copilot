// Opening a knowledge document (an SOP) in the chat's side viewer from anywhere inside an answer: the Sources panel,
// an inline reference in the text. ChatView provides the opener; outside a chat (e.g. the role guide) there is none,
// and references render as plain text.
import { createContext, useContext, useEffect, useState } from 'react'

/** Open document `sopId` and highlight `section` ("5.2"; a top-level "5" highlights the whole section). */
export type OpenSop = (sopId: string, section?: string | null) => void

export const SopViewerContext = createContext<OpenSop | null>(null)

/** The opener, or null when no viewer is available here. */
export const useSopViewer = () => useContext(SopViewerContext)

// Document titles by id, so an answer can name a document ("SOP-SM-001") by its title. Filled from the role guide's
// document list at sign-in and from each answer's sources; screens showing answers re-render when titles arrive.
const titles = new Map<string, string>()
const listeners = new Set<() => void>()

/** Remember document titles ({id, title}); answers already on screen pick them up. */
export function rememberDocTitles(docs: { id: string; title: string }[]): void {
  let changed = false
  for (const d of docs) {
    if (d.id && d.title && titles.get(d.id.toUpperCase()) !== d.title) { titles.set(d.id.toUpperCase(), d.title); changed = true }
  }
  if (changed) listeners.forEach((l) => l())
}

/** The title of document `id`, if known. */
export const docTitle = (id: string) => titles.get(id.toUpperCase())

/** Re-renders the caller when new titles arrive; returns a counter that changes with them. */
export function useDocTitles(): number {
  const [n, bump] = useState(0)
  useEffect(() => {
    const l = () => bump((x) => x + 1)
    listeners.add(l)
    return () => { listeners.delete(l) }
  }, [])
  return n
}
