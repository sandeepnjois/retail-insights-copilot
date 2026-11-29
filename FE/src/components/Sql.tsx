import { useRef } from 'react'
import { formatSql, highlightSql } from '../sqlFormat'

// Read-only and editable SQL views; formatting and colouring live in sqlFormat.tsx.

/** Read-only SQL, formatted and coloured. `raw` keeps the layout as written (still coloured). */
export function SqlBlock({ sql, raw = false, className = '' }: { sql: string; raw?: boolean; className?: string }) {
  const text = raw ? sql : formatSql(sql)
  return <pre className={`sql-block ${className}`}><code>{highlightSql(text)}</code></pre>
}

/** Editable SQL with live colouring: a transparent textarea over a highlighted copy that scrolls with it. */
export function SqlEditor({ value, onChange, rows = 12, label }: {
  value: string; onChange: (v: string) => void; rows?: number; label?: string
}) {
  const shadow = useRef<HTMLPreElement>(null)
  const sync = (e: React.UIEvent<HTMLTextAreaElement>) => {
    if (shadow.current) {
      shadow.current.scrollTop = e.currentTarget.scrollTop
      shadow.current.scrollLeft = e.currentTarget.scrollLeft
    }
  }
  return (
    <div className="sql-editor">
      <pre ref={shadow} className="sql-editor-shadow" aria-hidden="true"><code>{highlightSql(value)}{'\n'}</code></pre>
      <textarea value={value} rows={rows} wrap="off" spellCheck={false} autoCapitalize="off" autoCorrect="off"
                aria-label={label} onChange={(e) => onChange(e.target.value)} onScroll={sync} />
    </div>
  )
}
