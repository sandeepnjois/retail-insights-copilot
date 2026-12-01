# Skill: documents (DOCX, PDF, Markdown)

Call create_document(document, formats). One document model renders to every format asked for, e.g.
formats ["docx", "pdf"] when the user wants both.

Structure
- title: what + scope + period. subtitle: who it is for or the question it answers.
- summary: the executive summary, 2-4 sentences: the answer first, then the one or two things that matter most,
  with citations. Someone who reads only this should know the result.
- sections: 2-6, each with a heading that states a finding ("Three of four regions missed target"),
  not a topic ("Results"). Order: result, drivers, what the standards require, recommended actions.
- include_sources: keep true; the Sources list is built from the ids you cite.

Blocks
- paragraph: short (2-4 sentences). Markdown **bold** for the one number or verdict that matters.
- bullets: actions, drivers, findings. Start with the verb or the subject; one idea each.
- kpis: 1-4 headline tiles at the top of a section. value copied from a source, with source_id; status good /
  warn / bad when a standard or target says so.
- table: the rows behind a finding (columns: only the ones a reader needs; labels for readable headers).
  For long results show up to 25 rows; offer the full data as a spreadsheet instead.
- chart: reuse the conversation's chart (chart_id) or a new one (chart: column for comparisons across items,
  bar for rankings with long names, line for trends over periods, pie / donut only for share of a whole with
  at most 6 slices).
- callout: one standard, risk or required action that must not be missed (tone warn / bad / good / info).
- image: a generated illustration (I#), rarely; never instead of a chart.

Length: a summary of a short chat is 1-2 pages; a full review 3-5. Don't repeat the same number in several places.
