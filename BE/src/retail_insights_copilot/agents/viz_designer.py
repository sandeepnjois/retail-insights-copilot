"""🎨 Visualization Designer: A2A agent that designs charts as Vega-Lite specs (LLM-authored).

The orchestrator sends: what to show + the turn's data sources (columns, sample rows). The agent's
LLM writes a Vega-Lite spec that references the data BY NAME and calls `submit_chart`, which validates
it (schema, grounding, fields, one y-axis). Errors go back to the model, which fixes the spec and
resubmits. The browser renders accepted specs with vega-embed and attaches the real rows, so a chart
can never show numbers the data doesn't contain.

Prompt: `<namespace>.viz_designer` in the MLflow Prompt Registry; the data sources are passed in as
{{sources}} and the organisation's charting conventions as {{chart_guidance}} (use-case profile).

Run:  uv run python -m retail_insights_copilot.agents.viz_designer      (http://127.0.0.1:9103)
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, Literal

from a2a.helpers import new_data_part, new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import TaskState
from google.protobuf.json_format import MessageToDict
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from langgraph.errors import GraphRecursionError
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from pydantic import BaseModel, Field

from retail_insights_copilot import observability as obs
from retail_insights_copilot.agents.specialist import Specialist, serve_agent
from retail_insights_copilot.agents.vizspec import validate_spec
from retail_insights_copilot.config import settings
from retail_insights_copilot.copilot.a2a_client import unfloat
from retail_insights_copilot.llm import chat_model, use_model

log = logging.getLogger("a2a")
MAX_CHARTS = 1              # one card per result: a second chart would repeat the same table
SAMPLE_ROWS = 40

class SubmitChart(BaseModel):
    spec: Any = Field(description="A complete Vega-Lite v6 spec as a JSON object, and nothing else (title, description "
                                  "and default_view are arguments of this tool). Data by name only, e.g. "
                                  "{'name': 'D1'}.")
    title: str = Field("", description="Short title shown above the chart.")
    description: str = Field("", description="One sentence: what the chart shows and the takeaway.")
    default_view: Literal["table", "chart"] = Field("chart", description=(
        "Which tab the user sees first. 'table' when the exact items/values ARE the answer (top/bottom-N lists, "
        "lookups, a few rows to read); 'chart' when the shape matters (trends, comparisons against a target, "
        "distributions, many rows)."))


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
        sources = meta.get("sources", [])
        with obs.continue_trace(meta.get("trace_context"), self.spec.name, "AGENT",
                                inputs={"request": context.get_user_input(),
                                        "sources": [{"id": s.get("id"), "columns": s.get("columns"),
                                                     "rows": len(s.get("rows", []))} for s in sources]},
                                attributes={"agent": self.spec.key, "a2a.task_id": task.id}) as sp, \
                use_model(meta.get("llm_model")):        # the model the user picked for this turn
            try:
                charts, trace, usage, prompt_ref, declined = await self._run(context.get_user_input(), sources, meta,
                                                                             updater, task.id)
                text = (f"{len(charts)} chart(s) designed." if charts
                        else declined or "No valid chart could be produced.")
                sp.set_outputs({"result": text, "charts": [{"title": c["title"], "spec": c["spec"]} for c in charts],
                                "rejected_specs": sum(1 for x in trace if x["status"] == "error"), "usage": usage})
                await updater.add_artifact([new_text_part(text), new_data_part(
                    {"agent": self.spec.key, "charts": charts, "tool_trace": trace, "usage": usage,
                     "prompts": [prompt_ref]})], name="charts")
                await updater.complete()
            except Exception as e:  # noqa: BLE001
                log.exception("viz designer failed")
                obs.fail(sp, e)
                await updater.failed(updater.new_agent_message([new_text_part(f"Chart design failed: {e}")],
                                                               metadata={"event": "failed"}))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        """The user stopped the turn: report the task canceled (the request handler then cancels `execute`)."""
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        await updater.cancel(updater.new_agent_message([new_text_part("Chart design stopped")],
                                                       metadata={"event": "cancelled"}))

    async def _run(self, request: str, sources: list[dict], meta: dict, updater: TaskUpdater, task_id: str):
        if not sources:
            raise ValueError("no data sources were provided")
        columns = {s["id"]: list(s.get("columns", [])) for s in sources}
        data_rows = {s["id"]: s.get("rows", []) for s in sources}
        described = "\n".join(
            f"- {s['id']}: {s.get('title')} ({len(s.get('rows', []))} rows)\n  columns: {', '.join(columns[s['id']])}\n"
            f"  sample: {json.dumps(s.get('rows', [])[:SAMPLE_ROWS], default=str)}" for s in sources)
        charts: list[dict] = []
        trace: list[dict] = []
        rejections = 0

        def example_for(src_id: str) -> str:
            """A minimal valid spec over the real columns, offered after repeated rejections."""
            rows = data_rows.get(src_id) or [{}]
            num = next((c for c in columns[src_id] if isinstance(rows[0].get(c), (int, float))), None)
            cat = next((c for c in columns[src_id] if isinstance(rows[0].get(c), str)), None)
            if not (num and cat):
                return ""
            return ("\nA minimal valid example to build from:\n" + json.dumps(
                {"data": {"name": src_id}, "mark": "bar",
                 "encoding": {"y": {"field": cat, "type": "nominal", "sort": "-x"},
                              "x": {"field": num, "type": "quantitative"},
                              "tooltip": [{"field": cat}, {"field": num}]}}))

        async def submit_chart(spec: Any, title: str = "", description: str = "",
                               default_view: str = "chart") -> str:
            with obs.span("submit_chart", "TOOL", inputs={"title": title, "description": description,
                                                          "default_view": default_view, "spec": spec}) as sp:
                result = await validate_and_keep(spec, title, description, default_view)
                verdict = ("accepted" if result.startswith("Accepted") else
                           "not_used" if result.startswith("A chart was already accepted") else "rejected")
                sp.set_attributes({"validation": verdict})
                sp.set_outputs({"verdict": verdict, "feedback_to_model": result})
                if verdict == "rejected":
                    sp.set_status("ERROR")
                return result

        async def validate_and_keep(spec: Any, title: str, description: str, default_view: str) -> str:
            title = title or (spec.get("title") if isinstance(spec, dict) and isinstance(spec.get("title"), str) else "Chart")
            if isinstance(spec, str):            # models sometimes send the spec as a JSON string
                try:
                    spec = json.loads(spec)
                except json.JSONDecodeError as e:
                    return f"Rejected: `spec` is not valid JSON ({e.msg} at char {e.pos}). Send it as a JSON object."
            if isinstance(spec, dict) and spec.get("default_view") in ("table", "chart") and default_view == "chart":
                default_view = spec["default_view"]       # a tool argument written inside the spec still counts
            if charts:
                # one chart per result: a second submission (often a parallel call in the same response) is not a
                # failed chart, so it isn't recorded as one
                log.info("viz designer: extra chart '%s' ignored (limit %d)", title, MAX_CHARTS)
                return f"A chart was already accepted (limit {MAX_CHARTS}); this one was not used. Stop."
            step = f"viz-{uuid.uuid4().hex[:8]}"
            await updater.update_status(TaskState.TASK_STATE_WORKING, updater.new_agent_message(
                [new_text_part(f"Validating chart spec: {title}")],
                metadata={"event": "tool_call", "step_id": step, "tool": "submit_chart", "tool_title": "Chart check", "label": f"Validating chart spec: {title}"}))
            t0 = time.perf_counter()
            clean, errors = validate_spec(spec, columns, data_rows)
            ok = clean is not None
            if ok and charts:          # a parallel call got there first (no await between this check and append)
                await updater.update_status(TaskState.TASK_STATE_WORKING, updater.new_agent_message(
                    [new_text_part("Extra chart not used")],
                    metadata={"event": "tool_result", "step_id": step, "tool": "submit_chart", "tool_title": "Chart check", "status": "success"}))
                return f"A chart was already accepted (limit {MAX_CHARTS}); this one was not used. Stop."
            if ok:
                used = sorted({n["name"] for n in _named(clean)})
                charts.append({"spec": clean, "title": title, "description": description, "source_ids": used,
                               "default_view": default_view if default_view in ("table", "chart") else "chart"})
            trace.append({"tool_use_id": step, "tool_name": "submit_chart", "agent_name": self.spec.key,
                          "a2a_task_id": task_id, "input": {"title": title, "mark": _marks(spec)},
                          "status": "success" if ok else "error", "duration_ms": int((time.perf_counter() - t0) * 1000),
                          "error_message": "; ".join(errors)[:1000] or None})
            label = f"Chart accepted: {title}" if ok else f"Spec rejected ({len(errors)} issue(s)), revising"
            await updater.update_status(TaskState.TASK_STATE_WORKING, updater.new_agent_message(
                [new_text_part(label)],
                metadata={"event": "tool_result", "step_id": step, "tool": "submit_chart", "tool_title": "Chart check",
                          "status": "success" if ok else "error"}))
            if ok:
                return "Accepted. It will be rendered with the real data."
            nonlocal rejections
            rejections += 1
            log.info("viz spec rejected (%d): %s", rejections, "; ".join(errors)[:500])
            hint = example_for(next(iter(columns))) if rejections >= 2 else ""
            return "Rejected. Fix these and resubmit:\n- " + "\n- ".join(errors) + hint

        tool = StructuredTool.from_function(coroutine=submit_chart, name="submit_chart", args_schema=SubmitChart,
                                            description="Validate and submit ONE Vega-Lite chart spec (one call; "
                                                        "resubmit only after a rejection).")
        model = chat_model().bind_tools([tool])

        async def agent(state: MessagesState):
            return {"messages": [await obs.ainvoke_llm(model, state["messages"], self.spec.name, [tool])]}

        g = StateGraph(MessagesState)
        g.add_node("agent", agent)
        def on_tool_error(e: Exception) -> str:
            log.info("submit_chart call failed before validation: %s", str(e)[:400])
            return f"Tool call failed: {e}. Call submit_chart with arguments {{spec: <JSON object>, title, description}}."
        g.add_node("tools", ToolNode([tool], handle_tool_errors=on_tool_error))
        g.add_edge(START, "agent")
        g.add_conditional_edges("agent", tools_condition)
        g.add_edge("tools", "agent")
        graph = g.compile()
        out = {"messages": []}
        system, prompt_ref = await self.spec.system_prompt(meta, sources=described)
        try:
            out = await graph.ainvoke(
                {"messages": [SystemMessage(system), HumanMessage(request)]},
                {"recursion_limit": 20})
            declined = _declined(out["messages"])
            if not charts and not trace and not declined:   # replied without submitting or saying why: one nudge
                out = await graph.ainvoke(
                    {"messages": [*out["messages"], HumanMessage("Design the chart now and submit it with submit_chart.")]},
                    {"recursion_limit": 12})
        except GraphRecursionError:
            log.warning("viz designer hit the step limit after %d rejection(s); returning %d chart(s)",
                        rejections, len(charts))
        usage = {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0}
        for m in out["messages"]:
            if isinstance(m, AIMessage) and m.usage_metadata:
                usage["input_tokens"] += m.usage_metadata.get("input_tokens", 0)
                usage["output_tokens"] += m.usage_metadata.get("output_tokens", 0)
                usage["llm_calls"] += 1
        return charts, trace, usage, prompt_ref, _declined(out["messages"])


def _declined(messages: list) -> str:
    """The designer's "No chart needed: <reason>" reply, when it decided a chart doesn't help ('' otherwise)."""
    last = next((m for m in reversed(messages) if isinstance(m, AIMessage) and not m.tool_calls), None)
    text = (last.content if isinstance(last.content, str) else "") if last else ""
    return text.strip() if text.strip().lower().startswith("no chart needed") else ""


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
    name="Visualization Designer",   # card name, description and skills: use-case profile (agents.viz_designer.card)
    description="Designs charts for analytical answers: writes validated Vega-Lite specs over the turn's data "
                "sources, grounded by referencing data by name.",
    port=settings().a2a_viz_port,
    mcp_url="",
    prompt_name="viz_designer",
    citation_prefix="C",
)


def main() -> None:
    serve_agent(SPEC, VizExecutor(SPEC))


if __name__ == "__main__":
    main()
