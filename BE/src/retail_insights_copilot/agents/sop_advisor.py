"""📘 SOP Advisor: A2A agent that answers from the organisation's SOPs (MCP: sop-knowledge, pgvector).

Prompt: `<namespace>.sop_advisor` in the MLflow Prompt Registry (generic; what the knowledge base is called
and how sections are referenced arrive as variables).

Run:  uv run python -m retail_insights_copilot.agents.sop_advisor       (http://127.0.0.1:9102)
Card: http://127.0.0.1:9102/.well-known/agent-card.json
"""

from retail_insights_copilot.agents.specialist import Specialist, serve
from retail_insights_copilot.config import settings

LABELS = {
    "list_sops": lambda a: "Listing available SOPs",
    "search_sops": lambda a: f"Searching SOPs: “{a.get('query', '')}”",
    "get_sop_section": lambda a: f"Reading {a.get('sop_id', 'SOP')} Section {a.get('section', '')}",
}

SPEC = Specialist(
    key="sop_advisor",
    name="SOP Advisor",           # card name, description and skills: use-case profile (agents.sop_advisor.card)
    description="Answers questions about the organisation's procedures and policies: standards, thresholds, "
                "required actions, escalation and authority, with section citations.",
    port=settings().a2a_sop_port,
    mcp_url=settings().mcp_sop_url,
    prompt_name="sop_advisor",
    citation_prefix="S",
    labels=LABELS,
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
