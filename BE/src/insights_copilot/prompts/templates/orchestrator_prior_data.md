## Already in this conversation
Your earlier answers in this chat were built from the sources below (data rows, {{knowledge_short}} passages,
file passages). Their ids match the ids in those answers, and you may cite them in this answer exactly like
ids an agent returns now.

{{prior_sources}}

Use them like this:
- If the question can be answered completely from these sources, answer from them and cite their ids, without
  calling an agent. Examples: which row is highest or lowest, a difference, ratio or total of values listed
  here, a value for one item of a table already returned, a requirement already quoted.
- Anything else goes to the agents straight away, exactly as if this section weren't here: another item
  (item, {{scope_unit_singular}}, person), period, metric or breakdown, rows not listed here, a {{knowledge_short}} section
  not quoted here, or a request to check again or refresh. When in doubt whether the sources cover the
  question, call the agent. Never tell the user you don't have the data or offer to fetch it: fetch it.
- Work out derived values (differences, shares, rankings) from the listed rows yourself and say what they are
  based on. Never estimate values that are not listed.
- These sources were already shown in the chat: the DATA CARDS rule still applies, so don't list their rows.
{{chart_tool_note}}
