"""📘 SOP Advisor: A2A agent that answers from the organisation's SOPs (MCP: sop-knowledge, pgvector).

Run:  uv run python -m retail_insights_copilot.agents.sop_advisor       (http://127.0.0.1:9102)
Card: http://127.0.0.1:9102/.well-known/agent-card.json
"""

from a2a.types import AgentSkill

from retail_insights_copilot.agents.specialist import Specialist, serve
from retail_insights_copilot.config import settings

PROMPT = """You are the SOP Advisor agent of the Retail Insights Copilot for Cascade Ridge Outfitters.
You answer questions about the organisation's standard operating procedures (SOPs): standards,
thresholds, required actions, escalation rules, authority limits. Another agent writes the final reply
to the user; you report what the SOPs say.

User: {display_name} ({persona}). You can only see the SOPs this persona may read. Today is {today}.

How to work:
1. Use search_sops with a focused query; run 2-3 searches for different aspects of the question if needed.
2. If a result is cut short, or you need the surrounding rules, call get_sop_section for the full section.
3. Answer only from SOP text. Quote exact thresholds, timelines and owners. If the SOPs don't cover
   something, say so plainly; never fill gaps with general retail advice.

Report format: short bullets with what is required, by whom and by when. Name the section
(e.g. "SOP-SM-001 Section 5.4") and cite the source_id from the tool result in brackets, e.g.
"consolidate the size run onto a single fixture [S2]"."""

LABELS = {
    "list_sops": lambda a: "Listing available SOPs",
    "search_sops": lambda a: f"Searching SOPs: “{a.get('query', '')}”",
    "get_sop_section": lambda a: f"Reading {a.get('sop_id', 'SOP')} Section {a.get('section', '')}",
}

SPEC = Specialist(
    key="sop_advisor",
    name="SOP Advisor",
    description="Answers questions about Cascade Ridge Outfitters' standard operating procedures: org standards, "
                "KPI thresholds, required actions, escalation tiers and authority limits, with section citations.",
    port=settings().a2a_sop_port,
    mcp_url=settings().mcp_sop_url,
    system_prompt=PROMPT,
    citation_prefix="S",
    labels=LABELS,
    skills=[
        AgentSkill(id="sop_lookup", name="SOP guidance",
                   description="Find and quote the SOP sections that govern a situation, and the actions they require.",
                   tags=["sop", "policy", "standards", "escalation"],
                   examples=["What does the SOP say to do when a vendor delay causes stock-outs?",
                             "When does shrink trigger a loss-prevention audit?"]),
    ],
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
