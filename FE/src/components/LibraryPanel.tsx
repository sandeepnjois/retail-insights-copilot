import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, downloadUpload } from '../api'
import { badgeFor, dayGroup, describeSize, formatBytes, timeOf } from '../files'
import type { Upload } from '../types'
import { CloseIcon, DownloadIcon, PlusIcon, TrashIcon } from './Icons'
import { CreatedFiles } from './Outputs'
import { plural } from '../text'

/** "Your files": what the user uploaded and what the copilot created for them, newest first, grouped by day. */
export function LibraryPanel({ onClose, onUse, onOpenChat, refreshKey }: {
  onClose: () => void
  onUse: (u: Upload) => void                    // attach to the message being written in the open chat
  onOpenChat: (conversationId: string) => void
  refreshKey: number
}) {
  const [files, setFiles] = useState<Upload[] | null>(null)
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState<'uploaded' | 'created'>('uploaded')
  const [created, setCreated] = useState<{ n: number; bytes: number } | null>(null)
  const onCount = useCallback((n: number, bytes: number) => setCreated({ n, bytes }), [])

  useEffect(() => { api.uploads().then(setFiles).catch(() => { setFiles([]); setError('Could not load your files.') }) }, [refreshKey])
  useEffect(() => {                                     // keep processing rows fresh
    if (!files?.some((f) => f.status === 'processing')) return
    const t = setTimeout(() => api.uploads().then(setFiles).catch(() => {}), 2000)
    return () => clearTimeout(t)
  }, [files])
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === 'Escape' && (confirm ? setConfirm(null) : onClose())
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onClose, confirm])

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase()
    return (files ?? []).filter((f) => !q || f.filename.toLowerCase().includes(q) || f.summary?.toLowerCase().includes(q))
  }, [files, query])
  const total = (files ?? []).reduce((a, f) => a + f.size_bytes, 0)

  const remove = async (u: Upload) => {
    setConfirm(null)
    setFiles((l) => l?.filter((f) => f.upload_id !== u.upload_id) ?? null)
    await api.deleteUpload(u.upload_id).catch(() => { setError(`Couldn't delete ${u.filename}.`); api.uploads().then(setFiles) })
  }

  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="drawer library" role="dialog" aria-modal="true" aria-labelledby="lib-title" onMouseDown={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div>
            <h2 id="lib-title">Your files</h2>
            <div className="muted small">
              {tab === 'uploaded'
                ? (files ? `${files.length} file${files.length === 1 ? '' : 's'} · ${formatBytes(total)}` : 'Loading…')
                : (created ? `${created.n} file${created.n === 1 ? '' : 's'} · ${formatBytes(created.bytes)}` : 'Loading…')} · only you can see them
            </div>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><CloseIcon /></button>
        </header>
        <div className="lib-tabs" role="tablist">
          <button type="button" role="tab" aria-selected={tab === 'uploaded'} className={tab === 'uploaded' ? 'on' : ''}
                  onClick={() => setTab('uploaded')}>Uploaded</button>
          <button type="button" role="tab" aria-selected={tab === 'created'} className={tab === 'created' ? 'on' : ''}
                  onClick={() => setTab('created')}>Created</button>
        </div>
        {((tab === 'uploaded' ? files?.length : created?.n) ?? 0) > 4 && (
          <div className="library-search">
            <input type="search" placeholder="Search files" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search files" />
          </div>
        )}
        <div className="drawer-body">
          {tab === 'created' && <CreatedFiles query={query} refreshKey={refreshKey} onCount={onCount}
                                              onOpenChat={onOpenChat} />}
          {tab === 'uploaded' && <>
          {error && <div className="error-text small pad">{error}</div>}
          {files?.length === 0 && (
            <div className="library-empty">
              <p><strong>No files yet.</strong></p>
              <p className="muted">Attach PDFs, slide decks, Word documents, spreadsheets or text files to a chat with the
                paperclip, or drag them onto the chat. They appear here, with the chats that use them.</p>
            </div>
          )}
          {files && files.length > 0 && shown.length === 0 && <div className="muted small pad">No files match “{query}”.</div>}
          {shown.map((f, i) => {
            const g = dayGroup(f.created_at)
            const header = i === 0 || dayGroup(shown[i - 1].created_at) !== g ? <div className="lib-group">{g}</div> : null
            const b = badgeFor(f.doc_kind, f.filename)
            const expanded = open === f.upload_id
            return (
              <div key={f.upload_id}>
                {header}
                <article className={`lib-item ${expanded ? 'is-open' : ''} is-${f.status}`}>
                  <button type="button" className="lib-main" onClick={() => setOpen(expanded ? null : f.upload_id)} aria-expanded={expanded}>
                    <span className={`file-badge ${b.cls}`}>{f.status === 'processing' ? <span className="spinner light" /> : b.label}</span>
                    <span className="lib-text">
                      <span className="lib-name" title={f.filename}>{f.filename}</span>
                      <span className="lib-meta">
                        <time dateTime={f.created_at} title={new Date(f.created_at).toLocaleString()}>Uploaded {timeOf(f.created_at)}</time>
                        {' · '}{formatBytes(f.size_bytes)}
                        {f.status === 'ready' && <> · {describeSize(f)}</>}
                        {f.status === 'processing' && <> · reading file…</>}
                        {f.status === 'failed' && <span className="error-text"> · failed</span>}
                      </span>
                    </span>
                    <span className="chev">{expanded ? '▾' : '▸'}</span>
                  </button>
                  {expanded && (
                    <div className="lib-detail">
                      {f.status === 'failed' && <p className="error-text small">{f.error}</p>}
                      {f.summary && <p className="lib-summary">{f.summary}</p>}
                      {f.tables.length > 0 && (
                        <ul className="lib-tables">
                          {f.tables.map((t) => <li key={t.name}><code>{t.sheet}</code> {plural(t.row_count, 'row')} · {plural(t.columns.length, 'column')}</li>)}
                        </ul>
                      )}
                      {(f.metadata?.warnings ?? []).map((w) => <p key={w} className="muted small">⚠ {w}</p>)}
                      <div className="lib-chats">
                        <span className="muted small">Used in</span>
                        {f.conversations?.length
                          ? f.conversations.map((c) => (
                              <button key={c.conversation_id} type="button" className="lib-chat" onClick={() => onOpenChat(c.conversation_id)}>
                                {c.title ?? 'New chat'}
                              </button>))
                          : <span className="muted small">no chats yet</span>}
                      </div>
                      <div className="lib-actions">
                        {f.status !== 'failed' && (
                          <button type="button" onClick={() => onUse(f)}><PlusIcon size={13} />Use in this chat</button>
                        )}
                        <button type="button" className="icon-only" title="Download" aria-label={`Download ${f.filename}`}
                                onClick={() => downloadUpload(f).catch(() => setError('Download failed.'))}>
                          <DownloadIcon size={14} />
                        </button>
                        {confirm === f.upload_id ? (
                          <span className="lib-confirm">
                            Delete for good?
                            <button type="button" className="danger" onClick={() => remove(f)}>Delete</button>
                            <button type="button" onClick={() => setConfirm(null)}>Cancel</button>
                          </span>
                        ) : (
                          <button type="button" className="danger icon-only" title="Delete" aria-label={`Delete ${f.filename}`}
                                  onClick={() => setConfirm(f.upload_id)}><TrashIcon size={14} /></button>
                        )}
                      </div>
                    </div>
                  )}
                </article>
              </div>
            )
          })}
          </>}
        </div>
      </aside>
    </div>
  )
}
