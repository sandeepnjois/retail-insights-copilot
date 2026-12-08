"""🌳 Diagnostic Analyst: A2A agent that answers why-questions by walking the organisation's KPI driver trees.

    "why did <KPI> drop in <period>?" / "why is <unit>'s <KPI> so high?"
        orchestrator ──ask_diagnostic_analyst──► Diagnostic Analyst ──► list_driver_trees (preloaded): the blueprints
                                                                    ──► diagnose(tree, focus, baseline, ...)
                                                                    ──► drill_driver / driver_trend (more evidence)
                                                                    ◄── tree walk: root causes, path, hotspots  [D#]

A driver tree is the persona's procedural knowledge made explicit: how a KPI breaks down, which levers move each
driver, where to segment, and when a move matters. The walk itself is deterministic (diagnostics/engine.py), so the
same question gets the same diagnosis every time; the agent chooses the tree, the period and the baseline from the
question, asks for extra evidence where the walk points, and reasons over the result. Which trees exist, and who may
use them, is the admin's registry (app.driver_trees); the orchestrator only offers this agent when the user's
persona has at least one enabled tree.

Prompt: `<namespace>.diagnostic_analyst` in the MLflow Prompt Registry; the trees are preloaded through
list_driver_trees and passed in as {{preloaded_context}}.

Run:  uv run python -m insights_copilot.agents.diagnostic_analyst      (http://127.0.0.1:9107)
"""

from insights_copilot.agents.specialist import Specialist, serve
from insights_copilot.config import settings
from insights_copilot.usecase import usecase


def _periods(a: dict) -> str:
    f, t = a.get("focus_first"), a.get("focus_last")
    p = usecase().period
    return "" if f is None else f" ({p.name} {f})" if f == t else f" ({p.names} {f}-{t})"


LABELS = {
    "list_driver_trees": lambda a: "Reading the driver trees",
    "diagnose": lambda a: f"Walking the {str(a.get('tree_key', '')).replace('_', ' ')} driver tree{_periods(a)}",
    "drill_driver": lambda a: f"Breaking {str(a.get('node_id', 'a driver')).replace('_', ' ')} down by "
                              f"{str(a.get('dimension', '')).replace('_', ' ')}",
    "driver_trend": lambda a: f"Trend of {str(a.get('node_id', 'a driver')).replace('_', ' ')} by "
                              f"{usecase().period.name}",
}


def trees_brief(data: dict) -> str:
    """The driver trees this user may use, for the system prompt."""
    trees = data.get("trees") or []
    if not trees:
        return "No driver trees are available to this user."
    out = []
    for t in trees:
        lines = [f"### {t['name']} (tree_key: {t['tree_key']}, v{t['version']}; default baseline: "
                 f"{t['default_baseline']})", t.get("description") or ""]
        if t.get("kpis"):
            lines.append("Explains KPIs: " + ", ".join(t["kpis"]))
        if t.get("decomposition"):
            lines.append(f"Top level: {t['decomposition']}")
        lines.append("Nodes (× multiply, ÷ divide, + add, ~(+/−) influence with its expected effect):")
        lines.append(t["outline"])
        if t.get("guidance"):
            lines.append(f"How to read it: {t['guidance']}")
        if t.get("questions"):
            lines.append("Answers questions like: " + "; ".join(f'"{q}"' for q in t["questions"]))
        out.append("\n".join(x for x in lines if x))
    return "\n\n".join(out) + f"\n\nThe user's data access: {', '.join(data.get('data_scope') or []) or 'none'}."


SPEC = Specialist(
    key="diagnostic_analyst",
    name="Diagnostic Analyst",    # card name, description and skills: use-case profile (agents.diagnostic_analyst.card)
    description="Explains why a KPI moved by walking the organisation's governed KPI driver trees, and reports the "
                "root causes with their contributions, the segments where the move sits, and the evidence.",
    port=settings().a2a_diagnostic_port,
    mcp_url=settings().mcp_diagnostics_url,
    prompt_name="diagnostic_analyst",
    citation_prefix="D",
    labels=LABELS,
    preload_tool="list_driver_trees",
    preload_format=trees_brief,
)


def main() -> None:
    serve(SPEC)


if __name__ == "__main__":
    main()
