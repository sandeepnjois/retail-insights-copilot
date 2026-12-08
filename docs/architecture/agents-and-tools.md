# Agents and tools

## Specialist agents (A2A)

Every specialist is built from the same parts in `agents/specialist.py`:

```text
orchestrator ──A2A SendMessage (stream)──► SpecialistExecutor
                                               │ 1. read user context + prompt variables from metadata,
                                               │    render the agent's prompt from the registry
                                               │ 2. open an MCP session (user identity in headers)
                                               │ 3. LangGraph: agent ⇄ tools, the LLM decides
                                               │    every tool call -> A2A status update (SSE)
                                               ▼ 4. artifact: findings text + data (citations, trace)
```

An agent module is mostly a declaration:

```python
SPEC = Specialist(
    key="knowledge_advisor",
    name="Knowledge Advisor",         # display name and skills come from the use-case profile
    description="Answers questions about the organisation's procedures ...",
    port=settings().a2a_knowledge_port,
    mcp_url=settings().mcp_knowledge_url,
    prompt_name="knowledge_advisor",  # copilot.knowledge_advisor@production in the prompt registry
    citation_prefix="S",
    labels=LABELS,                    # how each tool call is described as a live step in the UI
)
```

Internal prefixes (`C` charts, `F` files) never appear in answer text; answers cite only `D`, `S`, `U` and `M`
(`CITE_PREFIXES` in the orchestrator).

There is no fixed workflow inside an agent: the graph is "think, maybe call tools, think", and the model
chooses which tools to call, in what order, and when it has enough to answer.

| Agent | Module | MCP server | Cites | Offered when |
|---|---|---|---|---|
| Data Analyst | `agents/data_analyst.py` | `tenant_data` | `D` | always |
| Knowledge advisor | `agents/knowledge_advisor.py` | `knowledge` | `S` | always |
| Visualization Designer | `agents/viz_designer.py` | (none: validates specs itself) | `C` (internal) | a data result could be charted |
| Document Analyst | `agents/document_analyst.py` | `user_docs` | `U` | the user attached files |
| Report Builder | `agents/report_builder.py` | `outputs` | `F` (internal) | the user asks for a file |
| Scenario Analyst | `agents/scenario_analyst.py` | `models` | `M` | the persona has an enabled model |
| Diagnostic Analyst | `agents/diagnostic_analyst.py` | `diagnostics` | `D` | the persona has an enabled driver tree |

Each agent serves its card at `http://127.0.0.1:<port>/.well-known/agent-card.json`. The orchestrator discovers
agents from their cards (`copilot/a2a_client.py`) and turns each into one tool, `ask_<agent>`.

## MCP servers

Built on FastMCP over streamable HTTP. `mcp_servers/common.py` gives every server the same plumbing:

- **Tracing**: every tool call is an `mcp.<tool>` span in the caller's trace (context from the request `_meta`).
- **Two Postgres pools**: `meta` (reads `app.*` metadata such as KPI definitions and entitlements) and `agent`
  (the least-privilege role, executes queries under row-level security).
- **The caller's scope**: resolved from trusted headers on every tool call (`caller(ctx)`).
- **`scoped_query`**: runs SQL in a read-only transaction with the user's scope set for RLS.

A tool is an async function with a docstring; the docstring is what the LLM reads to decide when to use it:

```python
@mcp.tool(title="Model details")
async def describe_model(ctx: Context, model_key: str) -> dict:
    """A model's full card: input JSON Schema, output columns, training data and period, fit metrics,
    limitations."""
    _, models = await _available(ctx)
    ...
```

| Server | Module | Port | What its tools do |
|---|---|---|---|
| `tenant_data` | `mcp_servers/tenant_data.py` | 8101 | governed KPIs, verified queries, guarded read-only SQL |
| `knowledge` | `mcp_servers/knowledge.py` | 8102 | hybrid search (pgvector + full text) and section reads over the knowledge base |
| `user_docs` | `mcp_servers/user_docs.py` | 8103 | search and read uploaded files; DuckDB SQL over their tables |
| `outputs` | `mcp_servers/outputs.py` | 8104 | check a document model against the conversation and render DOCX, PDF, PPTX, XLSX, CSV, MD, PNG |
| `models` | `mcp_servers/models.py` | 8105 | list, describe and run the predictive models granted to the persona |
| `diagnostics` | `mcp_servers/diagnostics.py` | 8106 | walk a KPI driver tree deterministically under RLS |

The tool lists are in the {doc}`../reference/api/index` (each server module).

## How to extend

- {doc}`../how-to/add-mcp-tool`
- {doc}`../how-to/add-agent`
