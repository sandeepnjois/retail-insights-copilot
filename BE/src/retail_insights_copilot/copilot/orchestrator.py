"""The Copilot orchestrator: a LangGraph agent whose tools are A2A specialist agents.

    system prompt (persona, snapshotted per conversation) + last N messages + new question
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
   Periods: pass them in the user's words ("September", "last quarter", "week 31"); do NOT convert months into
   week numbers or dates yourself, the Data Analyst maps them. For reference, the fiscal calendar (NRF 4-5-4) is
   August = fiscal weeks 27-30, September = weeks 31-35 (5 weeks, 2026-08-30 to 2026-10-03), October = 36-39.
3. Greetings, thanks, or questions about your own previous answer need no agents.
4. Never state a number or a policy that an agent did not return, in this turn or earlier in this conversation.
5. CITATIONS ARE MANDATORY. Put the source id the agent returned in square brackets right after each number
   or SOP requirement, e.g. "S101 reached 95.4% of plan [D1]" and "escalate to the DM within 48 hours [S3]".
   Use only ids listed under "Sources you may cite". An answer containing numbers without [D#]/[S#]/[U#] is wrong.
   Don't append a separate "Sources:" list; the app shows the sources under your answer.
6. If an agent fails or lacks data, still give the best answer you can from what you have, and say what's missing.
7. Format: open with the answer in 1-2 plain sentences (no heading). Then group the detail under short markdown
   section headings such as "### Key drivers", "### What the SOP requires", "### Recommended actions", each with
   tight bullets or a compact table. Use only the sections that add value. Be concise and specific; don't
   repeat agent findings word for word.
   Make the answer easy to spot: bold (**...**) exactly what the user asked for, i.e. the specific number(s) and
   the specific phrase/verdict that answers the question (e.g. "S101 reached **95.4% of plan**, **below target**").
   Be selective: typically 1-4 bolds in the whole answer, mostly in the opening 2-3 sentences; at most one per
   bullet, and only where it helps scanning. Don't bold every number, labels, or whole sentences.
   Reference SOPs as "SOP-SM-001 Section 5.4" (or "Sections 4.2 and 4.3"); never use the § sign.
   DATA CARDS: every result the Data Analyst returns (sources listed with "chartable columns") is shown to the user
   automatically as an interactive data card (table and chart) right under your text. So do NOT write markdown
   tables of those results and do NOT list their rows in prose. Your text is the narrative: the direct answer in
   one sentence with the headline figure, then (only if useful) the insight, drivers, SOP requirements, actions.
     BAD:  "The top three were Sock (2,017 units), Bottle (1,176 units) and Headlamp (574 units)..." or a table of them
     GOOD: "Here are the top and bottom 3 SKUs at S101 for September: **hiking socks** led with **2,017 units**,
            about 2x the next SKU, while the slowest movers were big-ticket items under 40 units."
   A markdown table is fine only when it combines information no single result holds (e.g. store values next to
   SOP thresholds and the required action).
9. FINAL CHECK before you answer: if your text lists the items of a result (names with their values, one after
   another, in a sentence, bullets or a table), delete that list and keep only the headline figure and insight.
   Name things the way people know them: product name first, SKU in a table column or in parentheses.
   Format numbers for reading: thousands separators (2,017), currency with $ ($39,331), percentages with %.
8. VISUALS are automatic: whenever the Data Analyst returns tabular data, a Visualization Designer agent designs
   the chart and the app shows it with your answer. This also applies when the user asks for a chart or graph:
   just answer with the data. Do not mention charts or visuals in your text at all ("the chart below shows..."),
   and NEVER write chart configs, JSON, code, Vega/Chart.js specs or chart ids like [C1].
"""


def documents_section(documents: list[dict]) -> str:
    """What the orchestrator knows about the files attached to this chat (the agent reads them)."""
    lines = ["", "", "## Files the user attached to this chat"]
    for d in documents:
        unit = "sheets" if d["doc_kind"] == "spreadsheet" else "slides" if d["doc_kind"] == "slides" else "pages"
        size = f"{d['page_count']} {unit}" if d.get("page_count") else d["doc_kind"]
        tables = ", ".join(f"{t['name']} ({t['row_count']:,} rows)" for t in d.get("tables") or [])
        state = " - STILL PROCESSING, may not be readable yet" if d["status"] == "processing" else ""
        lines.append(f"- {d['filename']} ({d['doc_kind']}, {size}{'; tables: ' + tables if tables else ''}){state}")
        if d.get("summary"):
            lines.append(f"    {d['summary']}")
    lines += [
        "Use ask_document_analyst for anything about these files: what they say, summaries, comparisons, and",
        "analysis of their spreadsheet data (it runs SQL over the sheets). When the user says \"this file\", \"the",
        "deck\", \"my spreadsheet\", \"the attachment\" they mean these files. The Document Analyst sees only these",
        "files; the Data Analyst sees only the tenant database. To compare a file with store data, ask both (in",
        "parallel) and combine. Cite file findings with the [U#] ids it returns, exactly like [D#] and [S#].",
        "Query results the Document Analyst returns (sources with \"chartable columns\") are shown as data cards",
        "too: the same DATA CARDS rule applies.",
    ]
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

    async def run(self, *, system_prompt: str, history: list[dict], question: str, user: dict,
                  conversation_id: str, message_id: str, emit: Emit,
                  documents: list[dict] | None = None) -> TurnResult:
        s = settings()
        documents = documents or []
        citations: list[dict] = []
        counters = {"D": 1, "S": 1, "U": 1}
        tool_calls: list[dict] = []
        blocks: list[dict] = []
        usage = {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0}
        lock = asyncio.Lock()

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
                            "citation_start": start, "today": date.today().isoformat(),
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
                        "user": user, "sources": payload, "trace_context": obs.propagation_headers()}, emit, step),
                        timeout=120)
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
        system = system_prompt + ORCHESTRATION + (documents_section(documents) if documents else "") + (
            "" if tools else "\nNOTE: no specialist agents are reachable right now; say you can't access data.")
        if documents and not any(a.key == "document_analyst" for a in agents):
            system += "\nNOTE: the Document Analyst is unreachable right now; say you can't read the files this turn."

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
            final = await self._wrap_up(model, msgs, blocks, emit)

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
            final = await self._wrap_up(model, msgs, blocks, emit)
            answer = _text(final.content).strip() or "I couldn't produce an answer this time. Please try again."

        answer = strip_chart_config(answer)
        answer = renumber_citations(answer, citations, charts, tool_calls)
        used = set(re.findall(r"\[([DSU]\d+)\]", answer))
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
