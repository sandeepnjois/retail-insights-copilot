/*
 * Files the copilot created: download cards (previews for images and infographics) under an answer, and the
 * library's Created tab.
 */
import { useEffect, useState } from 'react'
import { api, downloadOutput, outputUrl } from '../api'
import { dayGroup, describeOutput, FORMAT_BADGE, formatBytes, timeOf } from '../files'
import type { GeneratedFile } from '../types'
import { DownloadIcon, TrashIcon } from './Icons'

function Unverified({ f }: { f: GeneratedFile }) {
  if (!f.meta?.unverified_numbers?.length) return null
  return (
    <div className="output-warn" title={f.meta.unverified_numbers.join('\n')}>
      Some figures couldn't be matched to the data. Check them before sharing.
    </div>
  )
}

/** One file the copilot created: a download card, or a preview for images and infographics. */
export function OutputCard({ file }: { file: GeneratedFile }) {
  const [error, setError] = useState<string | null>(null)
  const b = FORMAT_BADGE[file.format] ?? { label: file.format.toUpperCase(), cls: 'k-text' }
  const download = () => { setError(null); downloadOutput(file).catch((e) => setError(e.message)) }
  const meta = [describeOutput(file), formatBytes(file.size_bytes)].filter(Boolean).join(' · ')
  if (file.format === 'png') {
    return (
      <figure className="output-image">
        <a href={outputUrl(file.file_id, true)} target="_blank" rel="noreferrer" title="Open full size">
          <img src={outputUrl(file.file_id, true)} alt={file.title} loading="lazy" />
        </a>
        <figcaption>
          <span className="output-title">{file.title}</span>
          {file.meta?.ai_generated && <span className="output-ai" title={file.meta.prompt}>AI-generated image</span>}
          <span className="muted small">{meta}</span>
          <button type="button" className="output-dl icon-only" onClick={download} title="Download" aria-label={`Download ${file.filename}`}>
            <DownloadIcon size={14} /></button>
        </figcaption>
        <Unverified f={file} />
        {error && <div className="error-text small">{error}</div>}
      </figure>
    )
  }
  return (
    <div className="output-card">
      <span className={`file-badge ${b.cls}`}>{b.label}</span>
      <span className="output-text">
        <span className="output-title" title={file.filename}>{file.title}</span>
        <span className="muted small">{meta}</span>
        <Unverified f={file} />
        {error && <span className="error-text small">{error}</span>}
      </span>
      <button type="button" className="output-dl icon-only" onClick={download} title="Download" aria-label={`Download ${file.filename}`}>
        <DownloadIcon size={14} />
      </button>
    </div>
  )
}

/** The files created with an answer: images first (they preview), then documents. */
export function OutputCards({ files }: { files: GeneratedFile[] }) {
  if (!files.length) return null
  const images = files.filter((f) => f.format === 'png')
  const docs = files.filter((f) => f.format !== 'png')
  return (
    <div className="outputs" aria-label="Files created">
      {docs.map((f) => <OutputCard key={f.file_id} file={f} />)}
      {images.length > 0 && <div className="output-images">{images.map((f) => <OutputCard key={f.file_id} file={f} />)}</div>}
    </div>
  )
}

/** The library's "Created" tab: every file the copilot made for the user, newest first, grouped by day. */
export function CreatedFiles({ query, onOpenChat, refreshKey, onCount }: {
  query: string
  onOpenChat: (conversationId: string) => void
  refreshKey: number
  onCount?: (n: number, bytes: number) => void
}) {
  const [files, setFiles] = useState<GeneratedFile[] | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    api.outputs().then(setFiles).catch(() => { setFiles([]); setError('Could not load your files.') })
  }, [refreshKey])
  useEffect(() => { if (files) onCount?.(files.length, files.reduce((a, f) => a + f.size_bytes, 0)) }, [files, onCount])

  const q = query.trim().toLowerCase()
  const shown = (files ?? []).filter((f) => !q || f.title.toLowerCase().includes(q) || f.filename.toLowerCase().includes(q))
  const remove = async (f: GeneratedFile) => {
    setConfirm(null)
    setFiles((l) => l?.filter((x) => x.file_id !== f.file_id) ?? null)
    await api.deleteOutput(f.file_id).catch(() => { setError(`Couldn't delete ${f.filename}.`); api.outputs().then(setFiles) })
  }
  if (files === null) return <div className="muted small pad">Loading…</div>
  return (
    <>
      {error && <div className="error-text small pad">{error}</div>}
      {files.length === 0 && (
        <div className="library-empty">
          <p><strong>Nothing created yet.</strong></p>
          <p className="muted">Ask in a chat for a report, a slide deck, an Excel export, an infographic or an image
            ("make a 5-slide deck of this"). The files appear here and under the answer.</p>
        </div>
      )}
      {files.length > 0 && shown.length === 0 && <div className="muted small pad">No files match “{query}”.</div>}
      {shown.map((f, i) => {
        const g = dayGroup(f.created_at)
        const header = i === 0 || dayGroup(shown[i - 1].created_at) !== g ? <div className="lib-group">{g}</div> : null
        const b = FORMAT_BADGE[f.format] ?? { label: f.format.toUpperCase(), cls: 'k-text' }
        const expanded = open === f.file_id
        return (
          <div key={f.file_id}>
            {header}
            <article className={`lib-item ${expanded ? 'is-open' : ''}`}>
              <button type="button" className="lib-main" onClick={() => setOpen(expanded ? null : f.file_id)} aria-expanded={expanded}>
                <span className={`file-badge ${b.cls}`}>{b.label}</span>
                <span className="lib-text">
                  <span className="lib-name" title={f.filename}>{f.title}</span>
                  <span className="lib-meta">
                    <time dateTime={f.created_at} title={new Date(f.created_at).toLocaleString()}>Created {timeOf(f.created_at)}</time>
                    {' · '}{formatBytes(f.size_bytes)}{describeOutput(f) && <> · {describeOutput(f)}</>}
                    {f.meta?.ai_generated && <> · AI-generated</>}
                  </span>
                </span>
                <span className="chev">{expanded ? '▾' : '▸'}</span>
              </button>
              {expanded && (
                <div className="lib-detail">
                  {f.format === 'png' && <img className="lib-output-thumb" src={outputUrl(f.file_id, true)} alt={f.title} loading="lazy" />}
                  <Unverified f={f} />
                  <div className="lib-chats">
                    <span className="muted small">From</span>
                    {f.conversation_id
                      ? <button type="button" className="lib-chat" onClick={() => onOpenChat(f.conversation_id!)}>
                          {f.conversation_title ?? 'New chat'}</button>
                      : <span className="muted small">a deleted chat</span>}
                  </div>
                  <div className="lib-actions">
                    <button type="button" className="icon-only" title="Download" aria-label={`Download ${f.filename}`}
                            onClick={() => downloadOutput(f).catch((e) => setError(e.message))}>
                      <DownloadIcon size={14} />
                    </button>
                    {confirm === f.file_id ? (
                      <span className="lib-confirm">
                        Delete for good?
                        <button type="button" className="danger" onClick={() => remove(f)}>Delete</button>
                        <button type="button" onClick={() => setConfirm(null)}>Cancel</button>
                      </span>
                    ) : (
                      <button type="button" className="danger icon-only" title="Delete" aria-label={`Delete ${f.filename}`}
                              onClick={() => setConfirm(f.file_id)}><TrashIcon size={14} /></button>
                    )}
                  </div>
                </div>
              )}
            </article>
          </div>
        )
      })}
    </>
  )
}
