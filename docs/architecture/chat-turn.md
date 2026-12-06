# Life of a chat turn

What happens between a person pressing Enter and the answer appearing, and where each step lives in the code.

```mermaid
sequenceDiagram
    autonumber
    participant UI
    participant API as API (chat/service.py)
    participant R as Redis
    participant PG as Postgres
    participant O as Orchestrator
    participant A as Specialist agent (A2A)
    participant M as MCP server

    UI->>API: POST /api/conversations/{id}/messages
    API->>R: lock conversation, load context window (rebuild from Postgres on a miss)
    API->>R: session context (prompt variables)
    API->>PG: save user message + placeholder assistant message
    alt first question of a chat
        API->>PG: answer cache lookup
        PG-->>API: hit: copy that answer, done (no LLM calls)
    end
    API->>O: run turn (history, question, user, prompt variables)
    O->>A: ask_<agent>(request) over A2A (parallel where possible)
    A->>M: MCP tool calls (identity in trusted headers)
    M-->>A: rows / passages / files, with citation metadata
    A-->>O: findings + citations (status updates stream as agent steps)
    O-->>API: answer deltas, charts, files, diagnosis
    API-->>UI: SSE events
    API->>PG: final message, citations, tool-call audit, tokens
    API->>R: append to context window, release lock
    API-->>UI: suggestions, done
```

## Step by step

1. **Accept the turn** (`api/main.py`, `chat/service.py`). The route checks the session and credits, takes a
   short Redis lock on the conversation so two turns never race, and starts the turn as a background task.
   The SSE response only *observes* that task: if the browser disconnects, the turn still completes and is
   saved.
2. **Load context** (`chat/context_cache.py`). Postgres `app.messages` is the source of truth; Redis keeps the
   last few messages of the active branch, including the sources each assistant answer was built from. A
   miss, an expired key or a branch switch rebuilds the window from Postgres.
3. **Load prompt variables** (`prompts/session.py`). Built at sign-in from the use-case profile, the persona
   and the user, kept in Redis, rebuilt on a miss.
4. **Answer cache** (`chat/answer_cache.py`). Only for the first question of a chat without files: the same
   question in exactly the same data scope, with the same model, data, profile and prompt versions, is
   answered from the earlier answer without any LLM call.
5. **Orchestrate** (`copilot/orchestrator.py`). A LangGraph loop: the orchestrator LLM decides which
   specialists to ask; each becomes a tool call over A2A (`copilot/a2a_client.py`). Agents that run in parallel
   reserve citation id ranges (`D1`, `D101`, ...). Follow-ups that earlier sources fully answer are answered
   without new agent calls. KPI definitions ("what am I measured on", "how is X calculated", a KPI's target bands)
   come from the orchestrator's own `lookup_kpis` tool, which reads the user's governed KPI catalog from the app
   database without a specialist agent; its result is one `kpi_catalog` source, without the internal KPI codes.
6. **Specialists work** (`agents/specialist.py`). Each agent renders its prompt from the registry, opens an MCP
   session carrying the user's identity in trusted headers, and loops "think, maybe call tools, think". Every
   tool call is streamed back as an A2A status update, shown in the UI as a live agent step.
7. **Charts** (`agents/viz_designer.py`, `agents/vizspec.py`). Data results can be passed to the Visualization
   Designer, which writes a Vega-Lite spec. `vizspec.py` validates it (data by name only, real fields, one
   y-axis, no literal colours); the UI attaches the real rows.
8. **Finish** (`copilot/orchestrator.py`). Citations are renumbered to a compact `[D1] [S1] [U1] [M1]`
   sequence, at most three data cards are attached (charts first), and the final message, citations and
   tool-call audit are saved.
9. **Wrap up** (`chat/assist.py`). The lock is released; the first exchange gets an auto title, and one to
   three follow-up suggestions are generated, in parallel.

## SSE events

| Event | Payload | Shown as |
|---|---|---|
| `agent.step` | `id`, `agent`, `kind` (`delegate`, `tool_call`, or `lookup` for the copilot's own catalog lookup), `status` and a label | live activity under the question |
| `steer.applied` | `{texts}`: the notes the orchestrator took | "You added: ..." above the answer; the notes leave the queue |
| `answer.delta` | text | the answer as it is written |
| `chart` | `{chart, sources}` | a chart card |
| `diagnosis` | `{source}` | a driver-tree diagnosis card |
| `file` | `{file}` | a generated file card |
| `answer.completed` | the saved message | final render with citations and sources |
| `turn.cancelled` | the partial message | the answer so far, marked stopped |
| `suggestions` | list of questions (may be empty) | "ask next" chips |
| `done` | | end of stream |

## Stopping a turn

`POST /api/conversations/{id}/stop` works on whichever API worker receives it. The worker running the turn
cancels it directly; any other worker sets a short-lived Redis flag that the turn polls. Agents receive A2A
`tasks/cancel`, report the tool calls they already made (so the audit is complete), and stop. The partial
answer is saved with status `cancelled`, and the tokens used are charged.

## Steering a turn

While an answer is written, the composer queues what the user types (sent one by one when the answer is done). A
queued question can instead **steer** the running answer: `POST /api/conversations/{id}/steer` with the note. Like
Stop, it reaches the turn on any API worker: the worker running it appends to the turn's in-memory inbox, any other
worker pushes to the short-lived Redis list `conv:{id}:steer` that the turn polls. Before each orchestrator LLM call
the copilot node takes the notes waiting and adds them as a user message ("this changes or narrows the request, it
is not a new question"), so the next step (a delegation or the answer) follows them; if a note arrives while the final
answer is being written, the graph goes round once more and the text so far is reset. Each note taken is announced
with `steer.applied` and saved with the answer (`metadata.steering`). A note that arrives after the answer is written
is not applied, and the browser sends it as the next question instead. Steered answers are never stored in the
answer cache: they answer the question plus the notes.

## Citations

| Prefix | Source |
|---|---|
| `D` | a data result (KPI, SQL, verified query, driver segments) |
| `S` | a knowledge base passage |
| `U` | a passage or table from a file the user uploaded |
| `M` | a model estimate (forecast or what-if), never presented as an actual |

The prefixes are defined once in the orchestrator (`CITE_PREFIXES`) and matched by the UI's `Markdown.tsx`.
