import type { ReactNode } from 'react'
import { format } from 'sql-formatter'

// SQL for people to read: laid out one clause per line and coloured (keywords, functions, strings, numbers,
// :parameters, comments). Formatting changes whitespace and keyword case only, never the query itself.

const PY_PARAM = /%\((\w+)\)s/g          // governed KPI SQL uses psycopg %(name)s placeholders
const PY_MARK = '__pyparam_'

/** One clause per line, keywords upper case. Unparseable SQL is returned as it is. */
export function formatSql(sql: string): string {
  if (!sql?.trim()) return sql ?? ''
  try {
    const out = format(sql.replace(PY_PARAM, `:${PY_MARK}$1`), {
      language: 'postgresql', keywordCase: 'upper', tabWidth: 2, paramTypes: { named: [':'] },
    })
    return out.replace(new RegExp(`:${PY_MARK}(\\w+)`, 'g'), '%($1)s')
  } catch {
    return sql
  }
}

const KEYWORDS = new Set(`select from where and or not in is null as on join left right inner outer full cross using group by
  order having limit offset with recursive union all distinct case when then else end between like ilike asc desc over
  partition rows range exists any some cast interval true false nulls first last filter lateral values intersect except
  insert update delete into set returning window fetch next only`.split(/\s+/))
const TOKEN = new RegExp([
  String.raw`(?<cmt>--[^\n]*|/\*[\s\S]*?\*/)`,
  String.raw`(?<str>'(?:[^']|'')*'?)`,
  String.raw`(?<qid>"(?:[^"]|"")*"?)`,
  String.raw`(?<cast>::\s*[A-Za-z_]\w*(?:\[\])?)`,
  String.raw`(?<param>(?<![:\w]):[A-Za-z_]\w*|%\(\w+\)s|\$\d+)`,
  String.raw`(?<num>\b\d+(?:\.\d+)?\b)`,
  String.raw`(?<word>[A-Za-z_][\w$]*)`,
].join('|'), 'gi')

/** The SQL as React nodes with token classes (sql-kw, sql-fn, sql-str, ...). */
export function highlightSql(sql: string): ReactNode[] {
  const out: ReactNode[] = []
  let last = 0, i = 0
  for (const m of sql.matchAll(TOKEN)) {
    const at = m.index ?? 0
    if (at > last) out.push(sql.slice(last, at))
    const g = m.groups ?? {}
    const text = m[0]
    let cls = ''
    if (g.cmt) cls = 'sql-cmt'
    else if (g.str) cls = 'sql-str'
    else if (g.qid) cls = ''
    else if (g.cast) cls = 'sql-type'
    else if (g.param) cls = 'sql-param'
    else if (g.num) cls = 'sql-num'
    else if (g.word) {
      if (KEYWORDS.has(text.toLowerCase())) cls = 'sql-kw'
      else if (/^\s*\(/.test(sql.slice(at + text.length))) cls = 'sql-fn'
    }
    out.push(cls ? <span key={i++} className={cls}>{text}</span> : text)
    last = at + text.length
  }
  if (last < sql.length) out.push(sql.slice(last))
  return out
}
