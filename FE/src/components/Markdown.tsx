import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

const CITE = /\[([DS]\d+)\](?!\()/g

/** Markdown answer where inline source ids like [D1] / [S2] become clickable citation chips. */
export function Markdown({ text, onCite }: { text: string; onCite?: (id: string) => void }) {
  const linked = text.replace(CITE, '[$1](#cite-$1)')
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ href, children }) =>
            href?.startsWith('#cite-') ? (
              <button
                type="button"
                className={`cite cite-${href.slice(6, 7)}`}
                onClick={() => onCite?.(href.slice(6))}
                title="Show source"
              >
                {children}
              </button>
            ) : (
              <a href={href} target="_blank" rel="noreferrer">{children}</a>
            ),
          table: ({ children }) => <div className="table-wrap"><table>{children}</table></div>,
        }}
      >
        {linked}
      </ReactMarkdown>
    </div>
  )
}
