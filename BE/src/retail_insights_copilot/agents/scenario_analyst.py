"""🔮 Scenario Analyst: A2A agent that answers forecast and what-if questions with registered models (MCP: models).

    "what will sales look like next month?" / "what if we cut weekday labor hours by 10%?"
        orchestrator ──ask_scenario_analyst──► Scenario Analyst ──► list_models (preloaded): models for this persona
                                                                ──► run_model(model_key, inputs, purpose)  per scenario
                                                                ◄── estimate table + summary + assumptions  [M#]

The agent never estimates numbers itself: it maps the question onto a model's inputs, runs it, and reports the
estimate with its range, baseline and caveats. Which models exist, and who may use them, is the admin's model
registry (app.models); the orchestrator only offers this agent when the user's persona has at least one enabled model.

Prompt: `<namespace>.scenario_analyst` in the MLflow Prompt Registry; the models are preloaded through list_models
and passed in as {{preloaded_context}}.

Run:  uv run python -m retail_insights_copilot.agents.scenario_analyst      (http://127.0.0.1:9106)
"""

from retail_insights_copilot.agents.specialist import Specialist, serve
from retail_insights_copilot.config import settings

LABELS = {
    "list_models": lambda a: "Listing the available models",
    "describe_model": lambda a: f"Reading the {a.get('model_key', '')} model card",
    "run_model": lambda a: f"Running {a.get('model_key', 'a model')}" + (f": {a['purpose']}" if a.get("purpose") else ""),
}


def models_brief(data: dict) -> str:
    """The models this user may run, for the system prompt."""
    models = data.get("models") or []
    if not models:
        return "No predictive models are available to this user."
    out = []
    for m in models:
        lines = [f"### {m['name']} (model_key: {m['model_key']}, {m['kind']}, version {m.get('version') or 'n/a'})",
                 m.get("description") or ""]
        if t := m.get("trained_on"):
            lines.append(f"Trained on: {t.get('data', '')}, {t.get('period', '')}")
        lines.append("Inputs:")
        lines += [f"- {i}" for i in m.get("inputs") or []]
        if m.get("scope_input"):
            lines.append(f"(`{m['scope_input']}` defaults to the user's data access; set it only to narrow it.)")
        if m.get("examples"):
            lines.append("Answers questions like: " + "; ".join(f'"{e}"' for e in m["examples"]))
        if m.get("limitations"):
            lines.append("Limitations: " + " ".join(m["limitations"]))
        out.append("\n".join(x for x in lines if x))
    return "\n\n".join(out) + f"\n\nThe user's data access: {', '.join(data.get('data_scope') or []) or 'none'}."


SPEC = Specialist(
    key="scenario_analyst",
    name="Scenario Analyst",      # card name, description and skills: use-case profile (agents.scenario_analyst.card)
    description="Answers forecast and what-if questions by running the organisation's registered predictive models, "
                "and reports estimates with their ranges, baseline and assumptions.",
    port=settings().a2a_scenario_port,
    mcp_url=settings().mcp_models_url,
    prompt_name="scenario_analyst",
    citation_prefix="M",
    labels=LABELS,
    preload_tool="list_models",
    preload_format=models_brief,
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
