"""📘 Knowledge Advisor: A2A agent that answers from the organisation's knowledge documents (MCP: knowledge, pgvector).

Prompt: `<namespace>.knowledge_advisor` in the MLflow Prompt Registry (generic; what the knowledge base is called
and how sections are referenced arrive as variables). Card name, description and skills: the use-case profile
(agents.knowledge_advisor.card).

Run:  uv run python -m insights_copilot.agents.knowledge_advisor       (http://127.0.0.1:9102)
Card: http://127.0.0.1:9102/.well-known/agent-card.json
"""

from insights_copilot.agents.specialist import Specialist, serve
from insights_copilot.config import settings
from insights_copilot.usecase import usecase

_SHORT = str((usecase().raw.get("context") or {}).get("knowledge_short") or "document")

LABELS = {
    "list_documents": lambda a: f"Listing available {_SHORT} documents",
    "search_knowledge": lambda a: f"Searching {_SHORT} documents: “{a.get('query', '')}”",
    "get_section": lambda a: f"Reading {a.get('doc_id', _SHORT)} Section {a.get('section', '')}",
}

SPEC = Specialist(
    key="knowledge_advisor",
    name="Knowledge Advisor",
    description="Answers questions about the organisation's procedures and policies: standards, thresholds, "
                "required actions, escalation and authority, with section citations.",
    port=settings().a2a_knowledge_port,
    mcp_url=settings().mcp_knowledge_url,
    prompt_name="knowledge_advisor",
    citation_prefix="S",
    labels=LABELS,
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
