"""🎨 Visualization Designer: A2A agent that designs charts as Vega-Lite specs (LLM-authored).

The orchestrator sends: what to show + the turn's data sources (columns, sample rows). The agent's
LLM writes a Vega-Lite spec that references the data BY NAME and calls `submit_chart`, which validates
it (schema, grounding, fields, one y-axis). Errors go back to the model, which fixes the spec and
resubmits. The browser renders accepted specs with vega-embed and attaches the real rows, so a chart
can never show numbers the data doesn't contain.

Run:  uv run python -m retail_insights_copilot.agents.viz_designer      (http://127.0.0.1:9103)
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

from a2a.helpers import new_data_part, new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import AgentSkill, TaskState
from google.protobuf.json_format import MessageToDict
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from pydantic import BaseModel, Field

from retail_insights_copilot.agents.specialist import Specialist, serve_agent
from retail_insights_copilot.agents.vizspec import validate_spec
from retail_insights_copilot.config import settings
from retail_insights_copilot.copilot.a2a_client import unfloat
from retail_insights_copilot.llm import chat_model

log = logging.getLogger("a2a")
MAX_CHARTS = 2
SAMPLE_ROWS = 40

PROMPT = """You are the Visualization Designer of the Retail Insights Copilot. You turn data into the
clearest possible chart by writing Vega-Lite v6 specs, then calling submit_chart.

Data you can use (reference ONLY by name; the app attaches the real rows):
{sources}

How to design
1. Pick the form from the data's job: trend over weeks -> line (x = fiscal_week as ordinal); compare a
   measure across stores/categories -> bar; ranking with long names -> horizontal bar sorted by value;
   share of a whole -> stacked bar (not pie); two measures of different scale -> two charts, never two y-axes.
2. Plot the measure the question is about (for KPI sources that is usually `value`, e.g. % of plan),
   not its raw components. Max 6 series; filter with a transform if there are more.
3. Targets/plan/thresholds: layer a `rule` mark at a constant ("y": {{"datum": 100}}) with a text label. Use
   the standard named in the question/findings (e.g. 100% of plan; shrink green <= 1.5, red > 2.0). Never plot
   a raw amount (e.g. plan $) on the same axis as a percentage. Status columns go in the tooltip, not color.
4. Always: a clear "title" (what + where + when), axis titles with units, number formats
   (e.g. ".1f" for %, "$,.0f" for money), and a tooltip encoding listing the key fields.
5. Use "data": {{"name": "<source id>"}} (or per layer). Never inline values, never urls.
6. Do NOT set colors, fonts, sizes or config; the app's design system themes the chart.
   Color only encodes series identity when there are several series (e.g. one line per store). Don't color
   by the same field that is already on the x/y axis (one bar per store needs no color legend).
7. Make 1 chart (2 only if the request truly needs two different views). If submit_chart returns errors,
   fix exactly those and resubmit. When accepted, reply with one sentence describing the chart.
8. You are only called when there is enough data to plot, so always submit a chart. A table in the analyst's
   findings is not a reason to skip: the chart is the visual companion to it."""


class SubmitChart(BaseModel):
    spec: dict[str, Any] = Field(description="A complete Vega-Lite v6 spec. Data by name only, e.g. {'name': 'D1'}.")
    title: str = Field(description="Short title shown above the chart.")
    description: str = Field(description="One sentence: what the chart shows and the takeaway.")


class VizExecutor(AgentExecutor):
    def __init__(self, spec: Specialist):
        self.spec = spec

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task
        if task is None:
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        meta = unfloat(MessageToDict(context.message.metadata))
        await updater.start_work(updater.new_agent_message([new_text_part("Designing a chart")],
                                                           metadata={"event": "started"}))
        try:
            charts, trace, usage = await self._run(context.get_user_input(), meta.get("sources", []), updater, task.id)
            text = f"{len(charts)} chart(s) designed." if charts else "No valid chart could be produced."
            await updater.add_artifact([new_text_part(text), new_data_part(
                {"agent": self.spec.key, "charts": charts, "tool_trace": trace, "usage": usage})], name="charts")
            await updater.complete()
        except Exception as e:  # noqa: BLE001
            log.exception("viz designer failed")
            await updater.failed(updater.new_agent_message([new_text_part(f"Chart design failed: {e}")],
                                                           metadata={"event": "failed"}))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError

    async def _run(self, request: str, sources: list[dict], updater: TaskUpdater, task_id: str):
        if not sources:
            raise ValueError("no data sources were provided")
        columns = {s["id"]: list(s.get("columns", [])) for s in sources}
        data_rows = {s["id"]: s.get("rows", []) for s in sources}
        described = "\n".join(
            f"- {s['id']}: {s.get('title')} ({len(s.get('rows', []))} rows)\n  columns: {', '.join(columns[s['id']])}\n"
            f"  sample: {json.dumps(s.get('rows', [])[:SAMPLE_ROWS], default=str)}" for s in sources)
        charts: list[dict] = []
        trace: list[dict] = []

        async def submit_chart(spec: dict, title: str, description: str) -> str:
            step = f"viz-{uuid.uuid4().hex[:8]}"
            await updater.update_status(TaskState.TASK_STATE_WORKING, updater.new_agent_message(
                [new_text_part(f"Validating chart spec: {title}")],
                metadata={"event": "tool_call", "step_id": step, "tool": "submit_chart", "label": f"Validating chart spec: {title}"}))
            t0 = time.perf_counter()
            clean, errors = validate_spec(spec, columns, data_rows)
            ok = clean is not None and len(charts) < MAX_CHARTS
            if ok:
                used = sorted({n["name"] for n in _named(clean)})
                charts.append({"spec": clean, "title": title, "description": description, "source_ids": used})
            trace.append({"tool_use_id": step, "tool_name": "submit_chart", "agent_name": self.spec.key,
                          "a2a_task_id": task_id, "input": {"title": title, "mark": _marks(spec)},
                          "status": "success" if ok else "error", "duration_ms": int((time.perf_counter() - t0) * 1000),
                          "error_message": "; ".join(errors)[:1000] or None})
            label = (f"Chart accepted: {title}" if ok else f"Chart limit ({MAX_CHARTS}) reached" if clean is not None
                     else f"Spec rejected ({len(errors)} issue(s)), revising")
            await updater.update_status(TaskState.TASK_STATE_WORKING, updater.new_agent_message(
                [new_text_part(label)],
                metadata={"event": "tool_result", "step_id": step, "tool": "submit_chart",
                          "status": "success" if ok else "error"}))
            if ok:
                return "Accepted. It will be rendered with the real data."
            if clean is not None:
                return f"Limit of {MAX_CHARTS} charts reached; stop."
            return "Rejected. Fix these and resubmit:\n- " + "\n- ".join(errors)

        tool = StructuredTool.from_function(coroutine=submit_chart, name="submit_chart", args_schema=SubmitChart,
                                            description="Validate and submit a Vega-Lite chart spec.")
        model = chat_model().bind_tools([tool])

        async def agent(state: MessagesState):
            return {"messages": [await model.ainvoke(state["messages"])]}

        g = StateGraph(MessagesState)
        g.add_node("agent", agent)
        g.add_node("tools", ToolNode([tool], handle_tool_errors=True))
        g.add_edge(START, "agent")
        g.add_conditional_edges("agent", tools_condition)
        g.add_edge("tools", "agent")
        graph = g.compile()
        out = await graph.ainvoke(
            {"messages": [SystemMessage(PROMPT.format(sources=described)), HumanMessage(request)]},
            {"recursion_limit": 12})
        if not charts and not trace:      # replied without ever submitting: one explicit nudge
            out = await graph.ainvoke(
                {"messages": [*out["messages"], HumanMessage("Design the chart now and submit it with submit_chart.")]},
                {"recursion_limit": 10})
        usage = {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0}
        for m in out["messages"]:
            if isinstance(m, AIMessage) and m.usage_metadata:
                usage["input_tokens"] += m.usage_metadata.get("input_tokens", 0)
                usage["output_tokens"] += m.usage_metadata.get("output_tokens", 0)
                usage["llm_calls"] += 1
        return charts, trace, usage


def _named(spec: dict):
    from retail_insights_copilot.agents.vizspec import _walk
    for path, node in _walk(spec):
        if (path.endswith("data") or path == "data") and "name" in node:
            yield node


def _marks(spec: Any) -> list[str]:
    from retail_insights_copilot.agents.vizspec import _walk
    out = []
    for _, node in _walk(spec):
        m = node.get("mark")
        if m is not None:
            out.append(m if isinstance(m, str) else m.get("type", "?") if isinstance(m, dict) else "?")
    return out


SPEC = Specialist(
    key="viz_designer",
    name="Visualization Designer",
    description="Designs charts for analytical answers: writes validated Vega-Lite specs over the turn's data "
                "sources (trends, comparisons, rankings, targets), grounded by referencing data by name.",
    port=settings().a2a_viz_port,
    mcp_url="",
    system_prompt=PROMPT,
    citation_prefix="C",
    skills=[AgentSkill(id="chart_design", name="Chart design",
                       description="Turn tabular results into the most suitable chart (Vega-Lite spec), with targets, "
                                   "tooltips and clear titles.",
                       tags=["chart", "visualization", "vega-lite"],
                       examples=["Show net sales vs plan by week for each store with the plan line"])],
)


def main() -> None:
    serve_agent(SPEC, VizExecutor(SPEC))


if __name__ == "__main__":
    main()
