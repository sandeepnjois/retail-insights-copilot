"""The Copilot orchestrator: a LangGraph agent whose tools are A2A specialist agents.

    system prompt (persona, snapshotted per conversation) + last N messages + new question
        │
        ▼
    START ─► copilot LLM ──tool calls?── yes ─► ask_data_analyst / ask_sop_advisor (A2A, parallel)
                ▲                                         │
                └────────────── findings + sources ◄──────┘
                          no ─► final answer (streamed token by token)

No fixed workflow: the model decides whether to call one agent, both, or none, and may go back
for more. Citations are collected from what the agents actually returned (not from the model's
memory) and attached to the answer.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import date

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.errors import GraphRecursionError
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from pydantic import BaseModel, Field

from retail_insights_copilot.agents.citations import describe
from retail_insights_copilot.config import settings
from retail_insights_copilot.copilot.a2a_client import AgentDirectory, Emit, RemoteAgent
from retail_insights_copilot.llm import chat_model

log = logging.getLogger("copilot")

ORCHESTRATION = """

## How you work in this chat
You coordinate specialist agents and write the final answer. Your tools:
- ask_data_analyst: numbers from the tenant database (sales vs plan, traffic, conversion, ATV, inventory and
  out-of-stocks, labor, margin, shrink, employees, any KPI), restricted to this user's stores.
- ask_sop_advisor: what the organisation's SOPs require (standards, thresholds, actions, escalations, authority).

Rules
1. Questions about performance or numbers -> ask_data_analyst. Questions about standards, policy or "what should
   I do" -> ask_sop_advisor. Independent data + policy questions -> call both in parallel. When the right SOP
   depends on the cause ("why did X happen and what should I do"), ask the Data Analyst for the root cause FIRST,
   then ask the SOP Advisor what the SOPs require for that specific cause.
   For "why" questions, ask the Data Analyst for a driver breakdown versus the rest of the quarter: traffic,
   conversion, ATV, out-of-stock rate by category, and sales by category.
2. The agents do NOT see this chat. Give each one a complete, self-contained request: who/which store, which
   period, which metric, and what you need back. Resolve "it", "that week" etc. from the conversation first.
3. Greetings, thanks, or questions about your own previous answer need no agents.
4. Never state a number or a policy that an agent did not return, in this turn or earlier in this conversation.
5. CITATIONS ARE MANDATORY. Put the source id the agent returned in square brackets right after each number
   or SOP requirement, e.g. "S101 reached 95.4% of plan [D1]" and "escalate to the DM within 48 hours [S3]".
   Use only ids listed under "Sources you may cite". An answer containing numbers without [D#]/[S#] is wrong.
   Don't append a separate "Sources:" list; the app shows the sources under your answer.
6. If an agent fails or lacks data, still give the best answer you can from what you have, and say what's missing.
7. Format: open with the answer in 1-2 plain sentences (no heading). Then group the detail under short markdown
   section headings such as "### Key drivers", "### What the SOP requires", "### Recommended actions", each with
   tight bullets or a compact table. Use only the sections that add value. Be concise and specific; don't
   repeat agent findings word for word.
   Make the key information pop: in the opening sentence, bold (**...**) the direct answer, i.e. the headline
   figure(s) and the verdict (e.g. "S101 reached **95.4% of plan**, **below target**"). In bullets, bold at most
   the one figure or phrase that matters most. Never bold whole sentences.
8. VISUALS are automatic: whenever the Data Analyst returns tabular data, a Visualization Designer agent decides
   whether a chart helps and designs it; it is shown under your answer. Don't offer or describe charts, and
   never write chart ids like [C1].
"""


class AskInput(BaseModel):
    request: str = Field(description="A complete, self-contained request for the specialist agent.")


class VizInput(BaseModel):
    request: str = Field(description="What the chart should show and why, e.g. 'Weekly % of plan for S101 vs the "
                                     "100% plan line, to show the late-August dip'.")
    source_ids: list[str] = Field(description="Data source ids (from Data Analyst replies) holding the rows to "
                                              "chart, e.g. ['D2'].")


@dataclass
class TurnResult:
    answer: str
    blocks: list[dict]                 # tool_use / tool_result content blocks (orchestrator level)
    citations: list[dict]
    tool_calls: list[dict]             # rows for app.tool_calls
    usage: dict = field(default_factory=dict)
    charts: list[dict] = field(default_factory=list)
    stop_reason: str = "end_turn"
    model: str = ""


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


class Copilot:
    def __init__(self, directory: AgentDirectory):
        self.directory = directory

    async def run(self, *, system_prompt: str, history: list[dict], question: str, user: dict,
                  conversation_id: str, message_id: str, emit: Emit) -> TurnResult:
        s = settings()
        citations: list[dict] = []
        counters = {"D": 1, "S": 1}
        tool_calls: list[dict] = []
        blocks: list[dict] = []
        usage = {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0}
        lock = asyncio.Lock()

        agents = await self.directory.all()
        prefix = {"data_analyst": "D", "sop_advisor": "S"}

        def make_tool(agent: RemoteAgent) -> StructuredTool:
            async def ask(request: str) -> str:
                step = f"copilot-{uuid.uuid4().hex[:8]}"
                await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "running",
                                          "target": agent.key, "label": f"Asking {agent.card.name}",
                                          "detail": request})
                async with lock:   # reserve a citation range so parallel agents never collide
                    p = prefix.get(agent.key, "X")
                    start = counters.get(p, 1)
                    counters[p] = start + 100
                t0 = time.perf_counter()
                try:
                    reply = await asyncio.wait_for(agent.ask(request, {
                        "user": user, "conversation_id": conversation_id, "message_id": message_id,
                        "citation_start": start, "today": date.today().isoformat()}, emit, step), timeout=240)
                except Exception as e:  # noqa: BLE001 - the orchestrator must still answer
                    log.exception("agent %s failed", agent.key)
                    await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "error",
                                              "target": agent.key, "label": f"{agent.card.name} unavailable"})
                    tool_calls.append({"tool_use_id": step, "tool_name": agent.tool_name, "agent_name": "copilot",
                                       "input": {"request": request}, "status": "error",
                                       "error_message": str(e)[:1000], "duration_ms": int((time.perf_counter() - t0) * 1000)})
                    return f"{agent.card.name} is unavailable right now ({type(e).__name__}). Answer without it."
                ms = int((time.perf_counter() - t0) * 1000)
                found = reply.data.get("citations", [])
                async with lock:
                    citations.extend(found)
                    ids = [c["id"] for c in found if c["id"].startswith(p)]
                    if ids:  # compact the reserved range down to what was used
                        counters[p] = max(int(i[1:]) for i in ids) + 1
                for k in ("input_tokens", "output_tokens", "llm_calls"):
                    usage[k] += int(reply.data.get("usage", {}).get(k, 0))
                for t in reply.data.get("tool_trace", []):
                    tool_calls.append({**t, "data_scope": user.get("stores", [])})
                tool_calls.append({"tool_use_id": step, "tool_name": agent.tool_name, "agent_name": "copilot",
                                   "a2a_task_id": reply.task_id, "input": {"request": request},
                                   "status": "success" if reply.state == "completed" else "error",
                                   "output": {"state": reply.state, "sources": [c["id"] for c in found]},
                                   "duration_ms": ms})
                await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate",
                                          "status": "done" if reply.state == "completed" else "error",
                                          "target": agent.key, "label": f"{agent.card.name} replied",
                                          "source_ids": [c["id"] for c in found], "duration_ms": ms})
                if reply.state != "completed":
                    return f"{agent.card.name} could not complete the request ({reply.state}): {reply.text}"
                chartable = [c for c in found if len((c.get("result") or {}).get("rows") or []) >= 3]
                if viz_agent and chartable and len(viz_jobs) < 2:
                    viz_jobs.append(asyncio.create_task(run_viz(viz_agent, request, chartable, reply.text)))
                sources = "\n".join(describe(c) for c in found) or "(no sources)"
                return (f"{agent.card.name} findings:\n{reply.text}\n\nSources you may cite (keep the ids in "
                        f"your answer, e.g. [{found[0]['id'] if found else 'D1'}]):\n{sources}")

            skills = "; ".join(f"{sk.name}: {sk.description}" for sk in agent.card.skills)
            return StructuredTool.from_function(coroutine=ask, name=agent.tool_name, args_schema=AskInput,
                                                description=f"Delegate to the '{agent.card.name}' agent (A2A). "
                                                            f"{agent.card.description} Skills: {skills}")

        charts: list[dict] = []

        viz_agent = next((a for a in agents if a.key == "viz_designer"), None)
        viz_jobs: list[asyncio.Task] = []

        async def run_viz(agent: RemoteAgent, analyst_request: str, srcs: list[dict], findings: str) -> None:
            """Ask the Visualization Designer (A2A) to chart a data reply. It decides whether a chart helps."""
            step = f"copilot-{uuid.uuid4().hex[:8]}"
            request = (f"User question: {question}\nData requested: {analyst_request}\n"
                       f"Analyst findings (for context):\n{findings[:1500]}\n\nDesign the chart that best helps the user see "
                       "the answer to their question in this data.")
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "running",
                                      "target": agent.key, "label": f"Asking {agent.card.name}",
                                      "detail": f"Visualise {', '.join(c['id'] for c in srcs)}"})
            t0 = time.perf_counter()
            payload = [{"id": c["id"], "title": c.get("title"), "columns": c["result"]["columns"],
                        "rows": c["result"]["rows"][:200]} for c in srcs]
            try:
                reply = await asyncio.wait_for(agent.ask(request, {"user": user, "sources": payload}, emit, step),
                                               timeout=120)
            except Exception as e:  # noqa: BLE001 - a chart is optional; never fail the turn for it
                log.warning("viz designer failed: %s", e)
                await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "error",
                                          "target": agent.key, "label": f"{agent.card.name} unavailable"})
                return
            if not reply.data.get("charts"):
                log.info("viz designer made no chart: %s", reply.text[:300])
            made = []
            async with lock:
                for ch in reply.data.get("charts", [])[: max(0, 2 - len(charts))]:
                    block = {"type": "chart", "id": f"C{len(charts) + 1}", "format": "vega-lite",
                             "agent": agent.key, **ch}
                    charts.append(block)
                    made.append(block)
            for blk in made:
                await emit("chart", {"chart": blk})
            for k in ("input_tokens", "output_tokens", "llm_calls"):
                usage[k] += int(reply.data.get("usage", {}).get(k, 0))
            tool_calls.extend(reply.data.get("tool_trace", []))
            ms = int((time.perf_counter() - t0) * 1000)
            tool_calls.append({"tool_use_id": step, "tool_name": agent.tool_name, "agent_name": "copilot",
                               "a2a_task_id": reply.task_id, "input": {"source_ids": [c["id"] for c in srcs]},
                               "status": "success", "output": {"charts": [m["id"] for m in made]}, "duration_ms": ms})
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "done",
                                      "target": agent.key, "duration_ms": ms,
                                      "label": f"{agent.card.name}: {len(made)} chart(s)" if made
                                               else f"{agent.card.name}: no chart needed"})

        tools = [make_tool(a) for a in agents if a.key != "viz_designer"]
        model = chat_model(streaming=True)
        bound = model.bind_tools(tools) if tools else model
        system = system_prompt + ORCHESTRATION + (
            "" if tools else "\nNOTE: no specialist agents are reachable right now; say you can't access data.")

        async def copilot(state: MessagesState):
            return {"messages": [await bound.ainvoke(state["messages"])]}

        g = StateGraph(MessagesState)
        g.add_node("copilot", copilot)
        g.add_node("tools", ToolNode(tools, handle_tool_errors=True))
        g.add_edge(START, "copilot")
        g.add_conditional_edges("copilot", tools_condition)
        g.add_edge("tools", "copilot")
        graph = g.compile()

        msgs: list[BaseMessage] = [SystemMessage(system)]
        for h in history:
            msgs.append(HumanMessage(h["text"]) if h["role"] == "user" else AIMessage(h["text"]))
        msgs.append(HumanMessage(question))

        final: AIMessage | None = None
        stop_reason = "end_turn"
        streamed = False
        try:
            async for mode, chunk in graph.astream({"messages": msgs}, {"recursion_limit": 14},
                                                   stream_mode=["messages", "updates"]):
                if mode == "messages":
                    piece, meta = chunk
                    if (meta.get("langgraph_node") == "copilot" and isinstance(piece, AIMessageChunk)
                            and not piece.tool_call_chunks and _text(piece.content)):
                        streamed = True
                        await emit("answer.delta", {"text": _text(piece.content)})
                    continue
                for node, update in chunk.items():
                    for m in (update or {}).get("messages", []):
                        if isinstance(m, AIMessage):
                            if m.usage_metadata:
                                usage["input_tokens"] += m.usage_metadata.get("input_tokens", 0)
                                usage["output_tokens"] += m.usage_metadata.get("output_tokens", 0)
                                usage["llm_calls"] += 1
                            for tc in m.tool_calls:
                                blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["name"],
                                               "input": tc["args"]})
                            if not m.tool_calls:
                                final = m
                        elif isinstance(m, ToolMessage):
                            blocks.append({"type": "tool_result", "tool_use_id": m.tool_call_id,
                                           "is_error": m.status == "error",
                                           "content": [{"type": "text", "text": _text(m.content)[:4000]}]})
                        if streamed and isinstance(m, AIMessage) and m.tool_calls:
                            await emit("answer.reset", {})   # text before a tool call was a preamble
                            streamed = False
        except GraphRecursionError:
            stop_reason = "max_steps"
            final = await self._wrap_up(model, msgs, blocks, emit)

        if viz_jobs:   # charts are designed in parallel with the answer; collect them before closing the turn
            await asyncio.wait(viz_jobs, timeout=120)
        answer = _text(final.content).strip() if final else ""
        if not answer:
            stop_reason = "fallback"
            final = await self._wrap_up(model, msgs, blocks, emit)
            answer = _text(final.content).strip() or "I couldn't produce an answer this time. Please try again."

        used = set(re.findall(r"\[([DS]\d+)\]", answer))
        for c in citations:
            c["cited"] = c["id"] in used
        return TurnResult(answer=answer, blocks=blocks, citations=citations, tool_calls=tool_calls,
                          usage=usage, charts=charts, stop_reason=stop_reason, model=s.llm_model)

    async def _wrap_up(self, model, msgs, blocks, emit) -> AIMessage:
        """Guarantee an answer: summarise whatever the agents returned, without further tool use."""
        gathered = "\n\n".join(c["text"] for b in blocks if b["type"] == "tool_result" for c in b["content"])
        prompt = msgs + [HumanMessage(
            "Write the best final answer now from the findings below, citing source ids exactly as given. "
            "Say clearly if something could not be determined.\n\n" + (gathered or "(no findings were returned)"))]
        await emit("answer.reset", {})
        out = None
        async for piece in model.astream(prompt):
            out = piece if out is None else out + piece
            if _text(piece.content):
                await emit("answer.delta", {"text": _text(piece.content)})
        return AIMessage(content=_text(out.content) if out else "")


def json_dumps(x) -> str:
    return json.dumps(x, default=str)
