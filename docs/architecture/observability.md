# Observability

Every chat turn is **one MLflow trace** that spans every process it touched: the API, the orchestrator, each
A2A agent and each MCP server (`observability.py`).

```text
chat_turn                          [API]  root span: question in, answer + sources out
├─ Copilot · LLM                          every orchestrator LLM call (messages, tool calls, tokens)
├─ ask_data_analyst                       delegation (W3C traceparent in the A2A message metadata)
│   └─ Data Analyst                [A2A agent process]
│       ├─ Data Analyst · LLM
│       ├─ run_sql                        the tool call as the agent saw it
│       │   └─ mcp.run_sql         [MCP server process] (traceparent in the MCP request _meta)
│       └─ ...
├─ ask_viz_designer -> Visualization Designer -> LLM, submit_chart
└─ Copilot · LLM                          the final answer
```

How it fits together:

- **Context propagation**: the W3C `traceparent` travels in A2A message metadata and in the MCP request `_meta`,
  so each process adds its spans to the same trace.
- **Explicit spans**: LLM and tool spans are created by our code (`obs.span`, `obs.annotate`), not by LangChain
  autolog, so cross-service spans attach to the tool call that made them and every agent shows one flat,
  chronological list.
- **Links back**: the trace id is saved on the assistant message (`metadata.trace_id`). The admin screen goes
  from any answer to its trace, and thumbs up or down feedback is attached to the trace as an assessment.
- **Audit**: independently of MLflow, every tool call of a turn (inputs, summarised result, timing, the SQL that
  ran) is saved in Postgres and shown on the admin screen.
- **Evals**: eval runs log their turns to their own MLflow experiment (`make eval`, `make eval-dashboard`).

When you add code that does meaningful work inside a turn (a tool, an external call, a slow step), wrap it in a
span and annotate it with the values someone debugging would want to see.

```bash
make mlflow   # open the MLflow UI; one trace per chat turn
```
