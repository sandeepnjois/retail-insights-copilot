# Add a tool to an MCP server

Tools are how agents touch data. Add a tool when an agent needs a capability it doesn't have: a new governed
calculation, a new kind of lookup, a call to another system.

## 1. Write the tool

Add an async function to the right server in `BE/src/.../mcp_servers/` and decorate it with `@mcp.tool`:

```python
from retail_insights_copilot.mcp_servers.common import Context, caller, pools, scoped_query


@mcp.tool(title="Weekly trend")
async def weekly_trend(ctx: Context, measure: str, weeks: int = 8) -> dict:
    """The last `weeks` weeks of one governed measure across the user's data scope, one row per week.

    Use it for "how has X been trending" questions. `measure` is a KPI key from list_kpis.
    """
    scope = await caller(ctx)                       # who is asking: from trusted headers, never from the LLM
    columns, rows, truncated = await scoped_query(  # read-only transaction, the user's scope, RLS applies
        pools(ctx).agent, scope, SQL, {"measure": measure, "weeks": weeks})
    return {"columns": columns, "rows": rows, "truncated": truncated}
```

Rules:

- **The docstring is the tool's documentation for the LLM.** Say what it returns, when to use it and what each
  argument means. It is also what appears in the {doc}`API reference </reference/api/index>`.
- **Get identity from `caller(ctx)`**, and query tenant data only through `scoped_query` on the `agent` pool.
  Never accept a user id, persona or scope as a tool argument.
- **Return JSON-serialisable data**: a dict with `rows`/`columns` for tables. Keep it small; the agent sees it.
- **Name things generically.** No domain words in the tool name, arguments or docstring: the same tool must
  make sense for any use case.
- Wrap meaningful steps in spans (`obs.span`, `obs.annotate`) so the trace shows what happened.

## 2. Make the result citable (tables only)

If the tool returns rows that should become a `[D#]` citation and a possible chart or table card, add its name
to the tool list in `_result_of` in `agents/specialist.py`.

## 3. Describe it as a live step

Each agent module has a `LABELS` dict that turns a tool call into the step shown under the question:

```python
LABELS = {
    ...
    "weekly_trend": lambda a: f"Reading the weekly trend of {a.get('measure', 'a measure')}",
}
```

## 4. Tell the agent (if needed)

Agents see every tool of their MCP server with its docstring, so a well-described tool often needs no prompt
change. If the agent should prefer it in specific situations, update its template
({doc}`change-a-prompt`).

## 5. Check it

```bash
make up                                            # restart: each MCP server runs in its own process
make chat Q="a question that needs the new tool"
make mlflow                                        # the trace shows the mcp.<tool> span with its inputs
```

Add a unit test for any logic that can run without services ({doc}`write-tests`).
