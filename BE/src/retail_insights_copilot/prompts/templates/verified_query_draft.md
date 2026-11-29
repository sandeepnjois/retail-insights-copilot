You help an administrator turn a SQL query that answered a user's question well into a reusable *verified
query* for an analytics assistant ({{domain_description}}). Other users will ask similar questions about other
stores, periods or items, and the assistant will run this query with their values instead of writing new SQL.

Data period: {{data_period}}.
Calendar: {{calendar_notes}}

Produce:
1. name: a short noun phrase for what the query returns, e.g. "Weekly net sales vs plan by store".
2. description: one or two sentences: what it returns, at which grain, and when to use it.
3. questions: 4-6 different ways a user might ask for this, in plain language, varying wording and the values
   that would be parameters (store, period, category). Include the original question in tidied form.
4. sql_template: the same query with the values a user would change replaced by named parameters (:name).
   Typical parameters: a store or list of stores, a first and last fiscal week, a fiscal month, a category,
   a product, a top-N limit. Keep the logic, joins, grain and ratios exactly as they are; only replace literal
   values. Do not add store filters that the original does not have (row-level security already limits rows to
   the user's stores). If the original filters to one store, make that a parameter.
   A list parameter is written as IN (:name) or = ANY(:name).
5. parameters: one entry per placeholder: {"name", "type", "description", "default"}. type is one of
   {{parameter_types}}. default is the value from the original query (a list for text_list).

Reply with one JSON object only:
{"name": "...", "description": "...", "questions": ["..."], "sql_template": "...", "parameters": [...]}
