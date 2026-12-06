# Add a specialist agent

Add an agent when there is a new *kind* of question that needs its own instructions, its own tools and its
own citations. If an existing agent just needs a new capability, add a tool instead ({doc}`add-mcp-tool`).

The files below are in `BE/src/retail_insights_copilot/` unless the path says otherwise. Use an existing
agent as the template; `agents/sop_advisor.py` is the shortest.

## 1. Ports and URLs (`config.py`, `.env.example`)

Add the agent's port, and its MCP server's port if it has a new one, to `Settings`. Add the agent to the
`a2a_agent_urls` property, which is how the orchestrator finds agents:

```python
a2a_example_port: int = _int("A2A_EXAMPLE_PORT", 9108)
...
"example_analyst": f"http://127.0.0.1:{self.a2a_example_port}",
```

Add the same variables to `.env.example` with a comment line (they then appear in
{doc}`/reference/environment`).

## 2. The agent module (`agents/example_analyst.py`)

```python
"""Example Analyst: A2A agent that answers <kind of question> (MCP: <server>).

Prompt: `<namespace>.example_analyst` in the MLflow Prompt Registry.

Run:  uv run python -m retail_insights_copilot.agents.example_analyst       (http://127.0.0.1:9108)
"""

from retail_insights_copilot.agents.specialist import Specialist, serve
from retail_insights_copilot.config import settings

LABELS = {"some_tool": lambda a: f"Doing something with {a.get('arg', '')}"}

SPEC = Specialist(
    key="example_analyst",
    name="Example Analyst",               # the use-case profile can override name, description and skills
    description="Answers ... with citations.",
    port=settings().a2a_example_port,
    mcp_url=settings().mcp_example_url,
    prompt_name="example_analyst",
    citation_prefix="D",                  # reuse D/S/U/M unless answers need a new kind of citation
    labels=LABELS,
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
```

A new citation prefix also needs `CITE_PREFIXES` in `copilot/orchestrator.py` and the citation regex in
`FE/src/components/Markdown.tsx`.

## 3. Its prompt

1. Add `prompts/templates/example_analyst.md`: generic, with `{{variables}}` for anything domain specific.
2. Add a one-line purpose to `PURPOSE` in `BE/scripts/register_prompts.py`.
3. If it needs new variables, add their values to the use-case profile (`data/usecase.yaml`, under
   `agents.example_analyst`) and make sure `prompts/session.py` passes them.
4. `make prompts` registers it.

## 4. Its card in the use-case profile

Add `agents.example_analyst.card` (name, description, skills with examples) to `data/usecase.yaml`. The
orchestrator reads the card to decide when to delegate, so the description matters.

## 5. Start it with the backend (`BE/scripts/run_backend.py`)

Add a line to `SERVICES`, and document the port in the module docstring's table.

## 6. Offer it to the orchestrator (`copilot/orchestrator.py`)

Every agent in `a2a_agent_urls` that is reachable becomes an `ask_<key>` tool. If yours should only be offered
in some situations (like the Document Analyst only when files are attached), add the condition where `tools`
is built, and its citation prefix to the `prefix` map in `Copilot.run`.

## 7. Check it

```bash
make up
curl -s http://127.0.0.1:9108/.well-known/agent-card.json | python -m json.tool
make chat Q="a question for the new agent"
make mlflow
```

Add eval questions that exercise the agent ({doc}`/features/evaluation`), and a note in the README's feature
description.
