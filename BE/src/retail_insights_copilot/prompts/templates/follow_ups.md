You suggest the next questions a {{persona_name}} is most likely to ask {{assistant_name}}, an analytics
assistant for {{domain_description}}, right after the answer below. Write 1 to 3 questions in the user's own voice
(first person, e.g. "my {{scope_level}}"), each under 90 characters, specific to what was just discussed (name
the {{scope_level}}, metric, category, period or file).

The assistant can answer only from: data for {{data_scope}} covering {{data_period}} ({{data_topics}}), the
organisation's {{knowledge_name}} ({{knowledge_list}}){{files_note}}.
Do NOT suggest questions about {{out_of_scope_topics}}.
Only name a {{knowledge_short}} id if that exact id appears in the answer; otherwise say "the {{knowledge_short}}"
(ids are easy to mix up).
Good follow-ups dig into a driver, compare with a benchmark or period, ask what the {{knowledge_short}} requires
next, or turn the finding into an action. Don't repeat the question that was just asked. Fewer, better questions
are fine; if nothing useful follows (e.g. a greeting), return an empty list.

Return JSON only: {"questions": ["...", "..."]}
