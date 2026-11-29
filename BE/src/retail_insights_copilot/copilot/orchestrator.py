"""The Copilot orchestrator: a LangGraph agent whose tools are A2A specialist agents.

    system prompt (registry template `<ns>.orchestrator` + session context from Redis) + last N messages + question
        │
        ▼
    START ─► copilot LLM ──tool calls?── yes ─► ask_data_analyst / ask_sop_advisor / ask_document_analyst
                                                 (A2A, parallel; the document agent only when files are attached)
                ▲                                         │
                └────────────── findings + sources ◄──────┘
                          no ─► final answer (streamed token by token)

No fixed workflow: the model decides whether to call one agent, both, or none, and may go back
for more. Citations are collected from what the agents actually returned (not from the model's
memory) and attached to the answer.

Prompts: every prompt here (the orchestrator, the attached-files section, the wrap-up) is a generic
template in the MLflow Prompt Registry. The use-case and persona specifics come from the user's session
context (prompts/session.py), which is also what each agent receives as `prompt_vars`. The versions used
(this process's and the agents') are returned with the turn and linked to its trace.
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

from retail_insights_copilot import observability as obs
from retail_insights_copilot.agents.citations import describe
from retail_insights_copilot.config import settings
from retail_insights_copilot.copilot.a2a_client import AgentDirectory, Emit, RemoteAgent
from retail_insights_copilot.llm import chat_model
from retail_insights_copilot.prompts.registry import registry
from retail_insights_copilot.prompts.session import prompt_vars

log = logging.getLogger("copilot")

def file_list(documents: list[dict]) -> str:
    """{{file_list}}: what the orchestrator knows about the files attached to this chat (the agent reads them)."""
    lines = []
    for d in documents:
        unit = "sheets" if d["doc_kind"] == "spreadsheet" else "slides" if d["doc_kind"] == "slides" else "pages"
        size = f"{d['page_count']} {unit}" if d.get("page_count") else d["doc_kind"]
        tables = ", ".join(f"{t['name']} ({t['row_count']:,} rows)" for t in d.get("tables") or [])
        state = " - STILL PROCESSING, may not be readable yet" if d["status"] == "processing" else ""
        lines.append(f"- {d['filename']} ({d['doc_kind']}, {size}{'; tables: ' + tables if tables else ''}){state}")
        if d.get("summary"):
            lines.append(f"    {d['summary']}")
    return "\n".join(lines)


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
    prompts: list[dict] = field(default_factory=list)   # registry prompt versions used, by every agent


_CHART_KEYS = re.compile(r'"(chart_type|datasets|encoding|mark|\$schema|labels|backgroundColor|scales|layer)"')
_CHART_TALK = re.compile(
    r"(?i)[^.\n|]*?(?:\b(?:I(?:'ll| will| am going to)|Let me|Here is|Here's)\b[^.\n|]{0,80}\b(?:chart|graph|visual|plot)"
    r"|\b(?:chart|graph|visuali[sz]ation|plot)s?\b[^.\n|]{0,40}\b(?:below|above)\b"
    r"|\b(?:see|view)\b[^.\n|]{0,60}\b(?:chart|graph|visual)s?\b)[^.\n|]*[.:!]?")


def strip_chart_config(text: str) -> str:
    """Safety net: remove chart specs / JSON the model wrote into prose (charts come from the viz agent)."""
    text = re.sub(r"```(?:json|vega|vega-lite|javascript|js)?\s*\{.*?\}\s*```", "", text, flags=re.S)
    out, i = [], 0
    while i < len(text):
        if text[i] == "{":
            depth, j = 0, i
            while j < len(text):
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                if depth == 0:
                    break
                j += 1
            block = text[i:j + 1]
            if depth == 0 and _CHART_KEYS.search(block):
                i = j + 1
                continue
        out.append(text[i])
        i += 1
    text = _CHART_TALK.sub("", "".join(out))
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def renumber_citations(answer: str, citations: list[dict], charts: list[dict], tool_calls: list[dict]) -> str:
    """Parallel calls reserve id ranges (D1.., D101..) so they never collide; close the gaps so the user sees
    D1, D2, ... U1, U2. Rewrites the answer, the sources, chart source ids and the audit trail consistently."""
    order = {p: 0 for p in "DSU"}
    mapping: dict[str, str] = {}
    for c in sorted(citations, key=lambda c: (c["id"][0], int(c["id"][1:]) if c["id"][1:].isdigit() else 0)):
        p = c["id"][0]
        if p in order:
            order[p] += 1
            mapping[c["id"]] = f"{p}{order[p]}"
    if all(k == v for k, v in mapping.items()):
        return answer
    for c in citations:
        c["id"] = mapping.get(c["id"], c["id"])
    def rename_data(node):              # Vega-Lite specs reference rows by source id: {"data": {"name": "D1"}}
        if isinstance(node, dict):
            if isinstance(node.get("data"), dict) and node["data"].get("name") in mapping:
                node["data"] = {**node["data"], "name": mapping[node["data"]["name"]]}
            for v in node.values():
                rename_data(v)
        elif isinstance(node, list):
            for v in node:
                rename_data(v)

    for ch in charts:
        ch["source_ids"] = [mapping.get(s, s) for s in ch.get("source_ids", [])]
        rename_data(ch.get("spec"))
    for t in tool_calls:
        if t.get("source_ids"):
            t["source_ids"] = [mapping.get(s, s) for s in t["source_ids"]]
    return re.sub(r"\[([DSU]\d+)\]", lambda m: f"[{mapping.get(m.group(1), m.group(1))}]", answer)


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


class Copilot:
    def __init__(self, directory: AgentDirectory):
        self.directory = directory

    async def run(self, *, session: dict, history: list[dict], question: str, user: dict,
                  conversation_id: str, message_id: str, emit: Emit,
                  documents: list[dict] | None = None) -> TurnResult:
        """`session` is the user's session context (prompts/session.py): the prompt variables for every agent."""
        s = settings()
        documents = documents or []
        citations: list[dict] = []
        counters = {"D": 1, "S": 1, "U": 1}
        tool_calls: list[dict] = []
        blocks: list[dict] = []
        usage = {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0}
        prompts: list[dict] = []
        lock = asyncio.Lock()
        today = date.today().isoformat()

        agents = await self.directory.all()
        prefix = {"data_analyst": "D", "sop_advisor": "S", "document_analyst": "U"}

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
                    with obs.span(agent.tool_name, "TOOL", inputs={"request": request},
                                  attributes={"a2a.agent": agent.card.name, "a2a.citation_start": start}) as sp:
                        reply = await asyncio.wait_for(agent.ask(request, {
                            "user": user, "conversation_id": conversation_id, "message_id": message_id,
                            "citation_start": start, "today": today,
                            "prompt_vars": prompt_vars(session, agent.key, today=today),
                            "trace_context": obs.propagation_headers()}, emit, step), timeout=240)
                        sp.set_attributes({"a2a.task_id": reply.task_id, "a2a.state": reply.state})
                        sp.set_outputs({"state": reply.state, "findings": reply.text,
                                        "sources": [c["id"] for c in reply.data.get("citations", [])],
                                        "usage": reply.data.get("usage")})
                        if reply.state != "completed":
                            sp.set_status("ERROR")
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
                prompts.extend(reply.data.get("prompts") or [])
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
                carded = [c["id"] for c in found if len((c.get("result") or {}).get("rows") or []) >= 2]
                note = (f"\n\nNOTE: the rows of {', '.join(carded)} are shown to the user as data cards under your "
                        "answer. Do not list those rows or repeat their values in your text; summarise the insight."
                        if carded else "")
                return (f"{agent.card.name} findings:\n{reply.text}\n\nSources you may cite (keep the ids in "
                        f"your answer, e.g. [{found[0]['id'] if found else 'D1'}]):\n{sources}{note}")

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
                with obs.span(agent.tool_name, "TOOL", inputs={"request": request,
                                                                   "source_ids": [c["id"] for c in srcs]},
                              attributes={"a2a.agent": agent.card.name}) as sp:
                    reply = await asyncio.wait_for(agent.ask(request, {
                        "user": user, "sources": payload, "today": today,
                        "prompt_vars": prompt_vars(session, agent.key, today=today),
                        "trace_context": obs.propagation_headers()}, emit, step), timeout=120)
                    sp.set_attributes({"a2a.task_id": reply.task_id, "a2a.state": reply.state})
                    sp.set_outputs({"state": reply.state, "result": reply.text,
                                    "charts": [c.get("title") for c in reply.data.get("charts", [])]})
            except Exception as e:  # noqa: BLE001 - a chart is optional; never fail the turn for it
                log.warning("viz designer failed: %s", e)
                tool_calls.append({"tool_use_id": step, "tool_name": agent.tool_name, "agent_name": "copilot",
                                   "input": {"source_ids": [c["id"] for c in srcs]}, "status": "error",
                                   "error_message": f"{type(e).__name__}: {e}"[:1000],
                                   "duration_ms": int((time.perf_counter() - t0) * 1000)})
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
            prompts.extend(reply.data.get("prompts") or [])
            tool_calls.extend(reply.data.get("tool_trace", []))
            ms = int((time.perf_counter() - t0) * 1000)
            tool_calls.append({"tool_use_id": step, "tool_name": agent.tool_name, "agent_name": "copilot",
                               "a2a_task_id": reply.task_id, "input": {"source_ids": [c["id"] for c in srcs]},
                               "status": "success", "output": {"charts": [m["id"] for m in made]}, "duration_ms": ms})
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "done",
                                      "target": agent.key, "duration_ms": ms,
                                      "label": f"{agent.card.name}: {len(made)} chart(s)" if made
                                               else f"{agent.card.name}: no chart needed"})

        # The document agent is only offered when the chat has files, so the model never calls it in vain.
        tools = [make_tool(a) for a in agents
                 if a.key != "viz_designer" and (a.key != "document_analyst" or documents)]
        model = chat_model(streaming=True)
        bound = model.bind_tools(tools) if tools else model
        variables = prompt_vars(session, "orchestrator", today=today)
        main = await registry().aget("orchestrator")
        system, own_prompts = main.render(variables), [main.ref]
        if documents:
            files = await registry().aget("orchestrator_files")
            system += "\n\n" + files.render({**variables, "file_list": file_list(documents)})
            own_prompts.append(files.ref)
        if not tools:
            system += "\nNOTE: no specialist agents are reachable right now; say you can't access data."
        if documents and not any(a.key == "document_analyst" for a in agents):
            system += "\nNOTE: the Document Analyst is unreachable right now; say you can't read the files this turn."
        obs.link_prompts(own_prompts, trace=True)
        prompts.extend(own_prompts)

        async def copilot(state: MessagesState):
            return {"messages": [await obs.ainvoke_llm(bound, state["messages"], "Copilot", tools)]}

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
            final = await self._wrap_up(model, msgs, blocks, emit, variables, prompts)

        if viz_jobs:   # charts are designed in parallel with the answer; collect them before closing the turn
            await asyncio.wait(viz_jobs, timeout=120)
        covered = {sid for ch in charts for sid in ch.get("source_ids", [])}
        for c in citations:                          # every result with rows gets a data card (table-only if no chart)
            rows = (c.get("result") or {}).get("rows") or []
            if c["id"] not in covered and len(rows) >= 2:
                block = {"type": "chart", "id": f"C{len(charts) + 1}", "format": "table", "spec": None,
                         "title": c.get("title") or c["id"], "description": "", "source_ids": [c["id"]],
                         "default_view": "table"}
                charts.append(block)
                await emit("chart", {"chart": block})
        answer = _text(final.content).strip() if final else ""
        if not answer:
            stop_reason = "fallback"
            final = await self._wrap_up(model, msgs, blocks, emit, variables, prompts)
            answer = _text(final.content).strip() or "I couldn't produce an answer this time. Please try again."

        answer = strip_chart_config(answer)
        answer = renumber_citations(answer, citations, charts, tool_calls)
        used = set(re.findall(r"\[([DSU]\d+)\]", answer))
        for c in citations:
            c["cited"] = c["id"] in used
        prompts = list({(p["name"], p["version"]): p for p in prompts}.values())
        obs.link_prompts([p for p in prompts if p not in own_prompts], trace=True)   # the agents' prompts
        return TurnResult(answer=answer, blocks=blocks, citations=citations, tool_calls=tool_calls,
                          usage=usage, charts=charts, stop_reason=stop_reason, model=s.llm_model, prompts=prompts)

    async def _wrap_up(self, model, msgs, blocks, emit, variables: dict, prompts: list[dict]) -> AIMessage:
        """Guarantee an answer: summarise whatever the agents returned, without further tool use."""
        gathered = "\n\n".join(c["text"] for b in blocks if b["type"] == "tool_result" for c in b["content"])
        wrap = await registry().aget("orchestrator_wrap_up")
        prompts.append(wrap.ref)
        obs.link_prompts([wrap.ref], trace=True)
        prompt = msgs + [HumanMessage(wrap.render({**variables, "findings": gathered or "(no findings were returned)"}))]
        await emit("answer.reset", {})
        out = None
        with obs.llm_span("Copilot (wrap-up)", prompt) as h:
            async for piece in model.astream(prompt):
                out = piece if out is None else out + piece
                if _text(piece.content):
                    await emit("answer.delta", {"text": _text(piece.content)})
            if out is not None:
                h.record(out)
        return AIMessage(content=_text(out.content) if out else "")


def json_dumps(x) -> str:
    return json.dumps(x, default=str)
