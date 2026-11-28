import { useEffect, useRef, useState } from 'react'
import { downloadUpload } from '../api'
import { describeSize, formatBytes } from '../files'
import type { Upload } from '../types'
import { FileChip } from './FileChip'
import { PaperclipIcon } from './Icons'

/** Header button: the files attached to this chat (every turn of the chat can use them). */
export function ChatFiles({ files }: { files: Upload[] }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !ref.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', close)
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close) }
  }, [open])
  const busy = files.some((f) => f.status === 'processing')
  return (
    <div className="chat-files" ref={ref}>
      <button type="button" className={`chat-files-btn ${open ? 'on' : ''}`} onClick={() => setOpen(!open)}
              aria-haspopup="dialog" aria-expanded={open} title="Files in this chat">
        {busy ? <span className="spinner" /> : <PaperclipIcon size={14} />}
        {files.length} file{files.length === 1 ? '' : 's'}
      </button>
      {open && (
        <div className="chat-files-pop" role="dialog" aria-label="Files in this chat">
          <div className="chat-files-head">Files in this chat<span className="muted small"> · every question here can use them</span></div>
          {files.map((f) => (
            <div key={f.upload_id} className="chat-file">
              <FileChip name={f.filename} kind={f.doc_kind} state={f.status === 'failed' ? 'failed' : f.status}
                        meta={f.status === 'ready' ? `${describeSize(f)} · ${formatBytes(f.size_bytes)}`
                              : f.status === 'failed' ? f.error ?? 'Failed' : 'Reading file…'}
                        title="Download" onClick={() => downloadUpload(f).catch(() => {})} />
              {f.summary && <p className="chat-file-summary">{f.summary}</p>}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
