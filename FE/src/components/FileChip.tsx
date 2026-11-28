import { badgeFor } from '../files'
import type { DocKind } from '../types'
import { CloseIcon } from './Icons'

/** One file as a compact chip: type badge, name, a status line, optional remove button. */
export function FileChip({ name, kind, meta, state = 'ready', progress, onRemove, onClick, title }: {
  name: string
  kind: DocKind | null
  meta?: string
  state?: 'uploading' | 'processing' | 'ready' | 'failed'
  progress?: number
  onRemove?: () => void
  onClick?: () => void
  title?: string
}) {
  const b = badgeFor(kind, name)
  const busy = state === 'uploading' || state === 'processing'
  return (
    <div className={`file-chip is-${state} ${onClick ? 'is-clickable' : ''}`} title={title ?? name}
         onClick={onClick} role={onClick ? 'button' : undefined} tabIndex={onClick ? 0 : undefined}
         onKeyDown={(e) => { if (onClick && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onClick() } }}>
      <span className={`file-badge ${b.cls}`}>{busy ? <span className="spinner light" /> : b.label}</span>
      <span className="file-text">
        <span className="file-name">{name}</span>
        {meta && <span className="file-meta">{meta}</span>}
      </span>
      {onRemove && (
        <button type="button" className="file-remove" aria-label={`Remove ${name}`} title="Remove"
                onClick={(e) => { e.stopPropagation(); onRemove() }}><CloseIcon size={12} /></button>
      )}
      {state === 'uploading' && progress != null && (
        <span className="file-progress" style={{ transform: `scaleX(${Math.max(0.04, progress)})` }} aria-hidden />
      )}
    </div>
  )
}
