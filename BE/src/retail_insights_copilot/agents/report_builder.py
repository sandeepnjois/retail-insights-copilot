"""📄 Report Builder: A2A agent that turns a conversation into files (MCP: outputs).

    "make a 5-slide deck of this for my weekly review" / "export that table to Excel" / "summarise this chat as a PDF"
        orchestrator ──create_output──► Report Builder ──► get_material (preloaded): answers, sources, charts
                                                       ──► read_skill(deck | document | ...)   only what it needs
                                                       ──► create_deck / create_document / export_data /
                                                           create_infographic / generate_image
                                                       ◄── files (stored, listed in the user's library)

The agent writes a document model (outputs/model.py), never file bytes: the outputs server validates it against
what the user was shown (sources by id, no invented numbers) and renders it deterministically, so the same model
can become a DOCX and a PDF, and the brand comes from configuration, not the model.

Prompt: `<namespace>.report_builder` in the MLflow Prompt Registry; the material is preloaded through get_material
and passed in as {{preloaded_context}}. Format skills are registry prompts `skill_<format>`, read on demand.

Run:  uv run python -m retail_insights_copilot.agents.report_builder      (http://127.0.0.1:9105)
"""

from retail_insights_copilot.agents.specialist import Specialist, serve
from retail_insights_copilot.config import settings

LABELS = {
    "get_material": lambda a: "Reading the conversation",
    "read_skill": lambda a: f"Reading the {a.get('name', '')} guide",
    "read_source": lambda a: f"Reading data {a.get('source_id', '')}",
    "create_document": lambda a: "Writing the document (" + ", ".join(f.upper() for f in a.get("formats") or ["docx"]) + ")",
    "create_deck": lambda a: "Building the slide deck",
    "create_infographic": lambda a: "Designing the infographic",
    "export_data": lambda a: f"Exporting data to {str(a.get('format', 'xlsx')).upper()}",
    "generate_image": lambda a: "Generating an image",
}


def material_brief(data: dict) -> str:
    skills = "\n".join(f"- {k}: {v}" for k, v in (data.get("skills") or {}).items())
    limits = data.get("limits") or {}
    images = ("Image generation is available (at most "
              f"{limits.get('images_per_turn', 3)} per request)." if data.get("images_enabled")
              else "Image generation is turned off: don't call generate_image.")
    return (f"{data.get('material', '')}\n\n# Format skills (read_skill before creating that format)\n{skills}\n\n"
            f"# Limits\n- Decks: at most {limits.get('max_slides', 20)} slides.\n- {images}")


SPEC = Specialist(
    key="report_builder",
    name="Report Builder",        # card name, description and skills: use-case profile (agents.report_builder.card)
    description="Creates files from the conversation: documents (DOCX, PDF, Markdown), slide decks (PPTX), "
                "spreadsheets (XLSX, CSV), infographics and generated images, grounded in the data the user saw.",
    port=settings().a2a_report_port,
    mcp_url=settings().mcp_outputs_url,
    prompt_name="report_builder",
    citation_prefix="F",
    labels=LABELS,
    preload_tool="get_material",
    preload_format=material_brief,
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
