import { Children, isValidElement, type ReactNode } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

const CITE = /\[([DS]\d+)\](?!\()/g
const LABEL = /^[A-Z][^.!?\n]{2,48}:$/        // e.g. "Recommended actions:"

function plain(node: ReactNode): string {
  return Children.toArray(node).map((c) =>
    typeof c === 'string' || typeof c === 'number' ? String(c)
      : isValidElement<{ children?: ReactNode }>(c) ? plain(c.props.children) : '').join('')
}

const Section = ({ children }: { children: ReactNode }) => <div className="md-section" role="heading" aria-level={3}>{children}</div>

/** Markdown answer: [D1]/[S2] become citation chips; headings and "Label:" lines become section headers. */
export function Markdown({ text, onCite }: { text: string; onCite?: (id: string) => void }) {
  // "§4.3" -> "Section 4.3" (older answers used the section sign)
  const linked = text.replace(/§\s?/g, 'Section ').replace(CITE, '[$1](#cite-$1)')
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => <Section>{children}</Section>,
          h2: ({ children }) => <Section>{children}</Section>,
          h3: ({ children }) => <Section>{children}</Section>,
          h4: ({ children }) => <Section>{children}</Section>,
          p: ({ children }) => {
            const t = plain(children).trim()
            // A short standalone label line ("Recommended actions:" / "**What the SOP requires**") is a section header
            const kids = Children.toArray(children)
            const boldOnly = kids.length === 1 && isValidElement(kids[0]) && kids[0].type === 'strong' && t.length <= 50
            if (LABEL.test(t) || boldOnly) return <Section>{t.replace(/:$/, '')}</Section>
            return <p>{children}</p>
          },
          a: ({ href, children }) =>
            href?.startsWith('#cite-') ? (
              <button type="button" className={`cite cite-${href.slice(6, 7)}`} onClick={() => onCite?.(href.slice(6))}
                      title="Show source">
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
