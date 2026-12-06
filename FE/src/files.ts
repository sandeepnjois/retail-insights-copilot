// Shared helpers for user uploads (composer chips, chat files, library).
import type { DocKind, GeneratedFile, OutputFormat } from './types'

/** File types the server can read (keep in sync with BE uploads/extract.py). */
export const ACCEPT = '.pdf,.pptx,.docx,.xlsx,.xlsm,.xls,.csv,.tsv,.md,.markdown,.txt'
export const MAX_UPLOAD_MB = 25                 // BE: UPLOAD_MAX_MB
export const MAX_FILES_PER_CHAT = 10            // BE: UPLOADS_PER_CONVERSATION

const EXT_KIND: Record<string, DocKind> = {
  pdf: 'pdf', pptx: 'slides', docx: 'document', xlsx: 'spreadsheet', xlsm: 'spreadsheet', xls: 'spreadsheet',
  csv: 'spreadsheet', tsv: 'spreadsheet', md: 'text', markdown: 'text', txt: 'text',
}
export const extOf = (name: string) => name.split('.').pop()?.toLowerCase() ?? ''
export const kindOf = (name: string): DocKind | null => EXT_KIND[extOf(name)] ?? null

/** Short badge text + colour class per kind. */
export const KIND_BADGE: Record<DocKind, { label: string; cls: string }> = {
  pdf: { label: 'PDF', cls: 'k-pdf' },
  slides: { label: 'PPT', cls: 'k-slides' },
  document: { label: 'DOC', cls: 'k-doc' },
  spreadsheet: { label: 'XLS', cls: 'k-sheet' },
  text: { label: 'TXT', cls: 'k-text' },
}

export function badgeFor(kind: DocKind | null, name: string) {
  if (!kind) return { label: extOf(name).slice(0, 4).toUpperCase() || 'FILE', cls: 'k-text' }
  const b = KIND_BADGE[kind]
  return extOf(name) === 'csv' ? { ...b, label: 'CSV' } : extOf(name) === 'md' ? { ...b, label: 'MD' } : b
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

/** "12 pages", "3 slides", "2 sheets · 1,204 rows" */
export function describeSize(u: { doc_kind: DocKind; page_count: number | null; tables?: { row_count: number }[] }): string {
  const n = u.page_count ?? 0
  if (u.doc_kind === 'spreadsheet') {
    const rows = (u.tables ?? []).reduce((a, t) => a + t.row_count, 0)
    return `${n} sheet${n === 1 ? '' : 's'} · ${rows.toLocaleString()} row${rows === 1 ? '' : 's'}`
  }
  if (u.doc_kind === 'slides') return `${n} slide${n === 1 ? '' : 's'}`
  if (u.doc_kind === 'pdf') return `${n} page${n === 1 ? '' : 's'}`
  return `${n} section${n === 1 ? '' : 's'}`
}

export const timeOf = (iso: string) =>
  new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })

/** Today / Yesterday / weekday / "12 Nov 2026" headings for the library. */
export function dayGroup(iso: string): string {
  const d = new Date(iso)
  const today = new Date(); today.setHours(0, 0, 0, 0)
  const days = Math.floor((today.getTime() - new Date(d).setHours(0, 0, 0, 0)) / 86_400_000)
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  if (days < 7) return d.toLocaleDateString(undefined, { weekday: 'long' })
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

/** A file in the composer: uploading (no server row yet) -> processing -> ready, or failed. */
export interface PendingFile {
  key: string
  name: string
  size: number
  progress: number
  upload: import('./types').Upload | null
  error: string | null
  abort?: () => void
  fromLibrary?: boolean           // picked from the library (removing it must not delete the file)
}
export const pendingState = (p: PendingFile): 'uploading' | 'processing' | 'ready' | 'failed' =>
  p.error || p.upload?.status === 'failed' ? 'failed' : !p.upload ? 'uploading' : p.upload.status === 'ready' ? 'ready' : 'processing'

// ---- files the copilot created (Report Builder) ----------------------------------------------------
/** Badge per format (colours shared with uploaded files). */
export const FORMAT_BADGE: Record<OutputFormat, { label: string; cls: string }> = {
  pptx: { label: 'PPT', cls: 'k-slides' }, docx: { label: 'DOC', cls: 'k-doc' }, pdf: { label: 'PDF', cls: 'k-pdf' },
  xlsx: { label: 'XLS', cls: 'k-sheet' }, csv: { label: 'CSV', cls: 'k-sheet' }, md: { label: 'MD', cls: 'k-text' },
  png: { label: 'PNG', cls: 'k-image' },
}

/** "5 slides", "2 pages", "1 sheet · 13 rows", "1080 × 2098 px" */
export function describeOutput(f: Pick<GeneratedFile, 'meta' | 'kind'>): string {
  const m = f.meta ?? {}
  const n = (v: number, one: string) => `${v.toLocaleString()} ${one}${v === 1 ? '' : 's'}`
  if (m.slides) return n(m.slides, 'slide')
  if (m.pages) return n(m.pages, 'page')
  if (m.sheets) return `${n(m.sheets, 'sheet')} · ${n(m.rows ?? 0, 'row')}`
  if (m.rows != null) return n(m.rows, 'row')
  if (m.width && m.height) return `${m.width} × ${m.height} px`
  return ''
}
