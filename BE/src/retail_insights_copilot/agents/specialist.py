"""A2A specialist agent = Agent Card + an LLM-driven LangGraph loop over MCP tools.

    orchestrator ──A2A SendMessage (stream)──► SpecialistExecutor
                                                   │ 1. read user context + prompt variables from metadata
                                                   │    and render the agent's prompt from the registry
                                                   │ 2. open an MCP session (user identity in headers)
                                                   │ 3. LangGraph: agent ⇄ tools, the LLM decides
                                                   │    every tool call -> A2A status update (SSE)
                                                   ▼ 4. artifact: findings text + data (citations, trace)

Tracing: the run is one `<Agent name>` span that continues the orchestrator's trace (W3C
`traceparent` from the message metadata); LangGraph autolog adds the LLM and tool spans, and each
MCP call forwards the trace context in its `_meta` so the MCP server's span joins the same trace.

Prompts: each agent's system prompt is a generic template in the MLflow Prompt Registry
(`<namespace>.<prompt_name>`, see prompts/registry.py). The orchestrator sends the user's session
context as `prompt_vars` in the message metadata; the agent adds its own per-call values (its name,
today, the preloaded catalog) and renders. The agent card (name, description, skills) comes from the
use-case profile, so nothing about the use case is written in agent code.

There is no fixed workflow: the graph is just "think -> maybe call tools -> think", and the
model chooses which MCP tools to call, in what order, and when it has enough to answer.

Stop: A2A `tasks/cancel` (sent when the user stops the turn) calls `cancel`, which reports the task as canceled
with the tool calls made so far (so the orchestrator can audit data that was already read); the SDK then cancels the
running `execute`, which closes the MCP session and the LLM stream.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

import uvicorn
from a2a.helpers import new_data_part, new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill, TaskState
from google.protobuf.json_format import MessageToDict
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import convert_mcp_tool_to_langchain_tool
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from starlette.applications import Starlette

from retail_insights_copilot import observability as obs
from retail_insights_copilot.agents.citations import CitationCollector
from retail_insights_copilot.llm import active_model, chat_model, use_model
from retail_insights_copilot.prompts.registry import registry
from retail_insights_copilot.prompts.session import fallback_vars
from retail_insights_copilot.prompts.usecase import usecase
from retail_insights_copilot.security.scope import InternalAuthMiddleware, internal_headers

log = logging.getLogger("a2a")
MAX_ROWS_TO_LLM = 120
MAX_ROWS_KEPT = 500          # rows kept with a citation (charts, CSV download)
ROLLUP_LABEL = "All (total)"  # the roll-up row of a KPI result, next to one row per unit of the user's scope


def _result_of(tool: str, data: dict) -> dict | None:
    """The tabular result behind a data citation, normalised to {columns, rows, truncated}."""
    rows = (data.get("rows") if tool in ("run_sql", "query_tables", "run_verified_query", "run_model", "diagnose",
                                         "drill_driver", "driver_trend") else data.get("by_store") if tool == "run_kpi"
            else data.get("weeks") if tool == "run_kpi_by_week" else None)
    if not rows:
        return None
    roll = data.get("rollup_across_your_stores") if tool == "run_kpi" else None
    if roll and roll.get("value") is not None:      # the whole scope's figure is part of the cited result
        rows = [*rows, {"store_id": ROLLUP_LABEL, **roll}]
    cols = data.get("columns") or list(dict.fromkeys(k for r in rows for k in r))
    return {"columns": cols, "rows": rows[:MAX_ROWS_KEPT],
            "truncated": bool(data.get("truncated")) or len(rows) > MAX_ROWS_KEPT}
CARD_PATH = "/.well-known/agent-card.json"


@dataclass
class Specialist:
    key: str                     # data_analyst
    name: str                    # Data Analyst
    description: str
    port: int
    mcp_url: str
    prompt_name: str             # registry prompt, e.g. data_analyst -> copilot.data_analyst
    citation_prefix: str         # D / S
    skills: list[AgentSkill] = field(default_factory=list)
    labels: dict = field(default_factory=dict)  # tool name -> callable(args) -> progress label
    # Context loaded through an MCP tool before the LLM starts (e.g. the data catalog), appended to the prompt
    preload_tool: str | None = None
    preload_format: Callable[[dict], str] | None = None
    # Called with the request ({"question": ...}) before the LLM starts, e.g. verified queries that may answer it;
    # the formatted result is added to the preloaded context (empty text = nothing relevant, nothing added)
    recall_tool: str | None = None
    recall_format: Callable[[dict], str] | None = None

    def __post_init__(self) -> None:
        """The use-case profile's `agents.<key>.card` overrides the generic defaults given in code."""
        card = usecase().card(self.key)
        self.name = card.get("name") or self.name
        self.description = " ".join(str(card.get("description") or self.description).split())
        if card.get("skills"):
            self.skills = [AgentSkill(id=sk["id"], name=sk["name"], description=" ".join(str(sk["description"]).split()),
                                      tags=list(sk.get("tags") or []), examples=list(sk.get("examples") or []))
                           for sk in card["skills"]]

    async def system_prompt(self, meta: dict, **extra) -> tuple[str, dict]:
        """Render this agent's registry prompt with the caller's prompt variables. Returns (text, prompt ref)."""
        prompt = await registry().aget(self.prompt_name)
        variables = {**(meta.get("prompt_vars") or fallback_vars(meta.get("user") or {})), "agent_name": self.name,
                     **{k: v for k, v in extra.items() if v is not None}}
        if meta.get("today"):
            variables["today"] = meta["today"]
        obs.link_prompts([prompt.ref])
        return prompt.render(variables), prompt.ref

    def card(self) -> AgentCard:
        return AgentCard(
            name=self.name, description=self.description, version="1.0.0",
            supported_interfaces=[AgentInterface(url=f"http://127.0.0.1:{self.port}/", protocol_binding="JSONRPC",
                                                 protocol_version="1.0")],
            capabilities=AgentCapabilities(streaming=True),
            default_input_modes=["text/plain"], default_output_modes=["text/plain", "application/json"],
            skills=self.skills)


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content or [])


def _summarise_for_llm(data: dict) -> dict:
    """Keep tool results compact for the LLM (full SQL/citations are tracked separately)."""
    out = {k: v for k, v in data.items() if k != "citation"}
    if isinstance(out.get("rows"), list) and len(out["rows"]) > MAX_ROWS_TO_LLM:
        out["rows"] = out["rows"][:MAX_ROWS_TO_LLM]
        out["note"] = f"showing first {MAX_ROWS_TO_LLM} of {data.get('row_count')} rows; aggregate further in SQL"
    if "results" in out:
        out["results"] = [{k: v for k, v in r.items() if k != "citation"} for r in out["results"]]
    return out


class SpecialistExecutor(AgentExecutor):
    def __init__(self, spec: Specialist):
        self.spec = spec
        self._live: dict[str, list[dict]] = {}     # task id -> tool calls so far (reported if the task is cancelled)

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task
        if task is None:
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        meta = MessageToDict(context.message.metadata)
        question = context.get_user_input()
        await updater.start_work(updater.new_agent_message(
            [new_text_part(f"{self.spec.name} is working on it")], metadata={"event": "started"}))
        user = meta.get("user") or {}
        with obs.continue_trace(meta.get("trace_context"), self.spec.name, "AGENT", inputs={"request": question},
                                attributes={"agent": self.spec.key, "a2a.task_id": task.id,
                                            "user.persona": user.get("persona"),
                                            "user.stores": ",".join(user.get("stores", []))}) as sp, \
                use_model(meta.get("llm_model")):        # the model the user picked for this turn
            trace: list[dict] = []
            self._live[task.id] = trace
            try:
                answer, payload = await self._run(question, meta, updater, task.id, trace)
                sp.set_outputs({"findings": answer, "sources": [c["id"] for c in payload["citations"]],
                                "tool_calls": len(payload["tool_trace"]), "usage": payload["usage"]})
                await updater.add_artifact([new_text_part(answer), new_data_part(payload)], name="findings")
                await updater.complete()
            except asyncio.CancelledError:
                log.info("%s: task %s stopped by the user after %d tool call(s)", self.spec.key, task.id, len(trace))
                sp.set_attributes({"cancelled": True, "tool_calls": len(trace)})
                raise
            except Exception as e:  # noqa: BLE001 - report failure as a task state, the caller decides
                log.exception("%s failed", self.spec.key)
                obs.fail(sp, e)
                await updater.failed(updater.new_agent_message(
                    [new_text_part(f"{self.spec.name} could not complete the request: {e}")],
                    metadata={"event": "failed", "error": str(e)[:500]}))
            finally:
                self._live.pop(task.id, None)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        """The user stopped the turn. Report the task canceled, with the tool calls made so far; the request handler
        then cancels the running `execute`."""
        trace = json.loads(json.dumps(self._live.get(context.task_id, []), default=str))
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        await updater.cancel(updater.new_agent_message(
            [new_text_part(f"{self.spec.name} stopped")], metadata={"event": "cancelled", "tool_trace": trace}))

    async def _run(self, question: str, meta: dict, updater: TaskUpdater, task_id: str,
                   trace: list[dict]) -> tuple[str, dict]:
        user = meta.get("user") or {}
        if not user.get("user_id") or not user.get("persona"):
            raise PermissionError("missing user context")
        collector = CitationCollector(self.spec.citation_prefix, int(meta.get("citation_start", 1)))
        files: list[dict] = []       # files a tool created (outputs MCP server): returned to the orchestrator
        headers = internal_headers(user["user_id"], user["persona"], meta.get("conversation_id", ""),
                                   meta.get("message_id", ""))
        client = MultiServerMCPClient({self.spec.key: {"transport": "streamable_http", "url": self.spec.mcp_url,
                                                       "headers": headers}})

        async with client.session(self.spec.key) as session:
            preloaded = ""
            if self.spec.preload_tool and self.spec.preload_format:
                pre = await session.call_tool(self.spec.preload_tool, {}, meta=obs.propagation_headers() or None)
                if not pre.isError:
                    data = pre.structuredContent or json.loads(pre.content[0].text)
                    preloaded = self.spec.preload_format(data)
            if self.spec.recall_tool and self.spec.recall_format:
                try:
                    rec = await session.call_tool(self.spec.recall_tool, {"question": question},
                                                  meta=obs.propagation_headers() or None)
                    if not rec.isError and (text := self.spec.recall_format(
                            rec.structuredContent or json.loads(rec.content[0].text))):
                        preloaded = f"{preloaded}\n\n{text}" if preloaded else text
                except Exception:  # noqa: BLE001 - recall is an optimisation; the agent works without it
                    log.exception("%s: %s failed", self.spec.key, self.spec.recall_tool)
            system, prompt_ref = await self.spec.system_prompt(meta, preloaded_context=preloaded)
            # MCP tools carry a display title (the spec's human-readable name) that the chat shows instead of the name
            tools = [self._wrap(convert_mcp_tool_to_langchain_tool(session, t), session, collector, trace, updater,
                                task_id, files, title=t.title or t.name.replace("_", " ").capitalize())
                     for t in (await session.list_tools()).tools]
            model = chat_model().bind_tools(tools)

            async def agent(state: MessagesState):
                return {"messages": [await obs.ainvoke_llm(model, state["messages"], self.spec.name, tools)]}

            g = StateGraph(MessagesState)
            g.add_node("agent", agent)
            g.add_node("tools", ToolNode(tools, handle_tool_errors=True))
            g.add_edge(START, "agent")
            g.add_conditional_edges("agent", tools_condition)
            g.add_edge("tools", "agent")
            out = await g.compile().ainvoke({"messages": [SystemMessage(system), HumanMessage(question)]},
                                            {"recursion_limit": 24})

        msgs = out["messages"]
        answer = _text_of(msgs[-1].content).strip() or "No findings."
        usage = {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0}
        for m in msgs:
            if isinstance(m, AIMessage) and m.usage_metadata:
                usage["input_tokens"] += m.usage_metadata.get("input_tokens", 0)
                usage["output_tokens"] += m.usage_metadata.get("output_tokens", 0)
                usage["llm_calls"] += 1
        prompts = [prompt_ref, *(t["prompt"] for t in trace if t.get("prompt"))]
        return answer, {"agent": self.spec.key, "citations": collector.items, "tool_trace": trace,
                        "usage": usage, "model": active_model(), "prompts": prompts, "files": files}

    def _wrap(self, tool, session, collector: CitationCollector, trace: list, updater: TaskUpdater, task_id: str,
              files: list | None = None, title: str | None = None):
        """Wrap an MCP tool: stream progress over A2A, register citations, record an audit trace.
        The call goes straight through the MCP session so the trace context can ride in `_meta`."""
        spec = self.spec

        async def run(**kwargs):
            # the span shows the call as the agent saw it; the MCP server's own span nests inside
            with obs.span(tool.name, "TOOL", inputs=kwargs, attributes={"agent": spec.key}) as sp:
                result, error = await call(**kwargs)
                if error is not None:
                    sp.set_outputs({"error": error})
                    sp.set_status("ERROR")
                    return error
                sp.set_outputs(result)
                return json.dumps(result, default=str)

        async def call(**kwargs) -> tuple[dict | None, str | None]:
            """Returns (result summarised for the LLM, None) or (None, error text)."""
            step_id = f"{spec.key}-{uuid.uuid4().hex[:8]}"
            label = spec.labels.get(tool.name, lambda a: tool.name.replace("_", " "))(kwargs)
            await updater.update_status(TaskState.TASK_STATE_WORKING, updater.new_agent_message(
                [new_text_part(label)],
                metadata={"event": "tool_call", "step_id": step_id, "tool": tool.name, "tool_title": title, "label": label,
                          "input": json.loads(json.dumps(kwargs, default=str))}))
            t0 = time.perf_counter()
            res = await session.call_tool(tool.name, kwargs, meta=obs.propagation_headers() or None)
            raw = "\n".join(c.text for c in res.content if getattr(c, "type", None) == "text")
            ms = int((time.perf_counter() - t0) * 1000)
            if res.isError:
                data, error = None, raw or f"{tool.name} failed"
            else:
                try:
                    data, error = json.loads(raw), None
                except json.JSONDecodeError:
                    data, error = None, raw
            source_ids: list[str] = []
            sql_text, row_count = None, None
            if data is not None:
                if "citation" in data:
                    source_ids.append(collector.add(data["citation"], spec.key, _result_of(tool.name, data)))
                    data["source_id"] = source_ids[-1]
                    sql_text, row_count = data["citation"].get("sql"), data["citation"].get("row_count")
                for r in data.get("results", []):
                    if "citation" in r:      # extra results with their own rows (e.g. a diagnosis's evidence tables)
                        r["source_id"] = collector.add(r["citation"], spec.key,
                                                       _result_of("run_sql", r) if r.get("rows") else None)
                        source_ids.append(r["source_id"])
                if "row_count" in data:
                    row_count = data["row_count"]
                if files is not None and data.get("files"):
                    files.extend(data["files"])
                    data = {k: v for k, v in data.items() if k != "files"}   # the LLM gets the short "created" list
            trace.append({"tool_use_id": step_id, "tool_name": tool.name, "agent_name": spec.key,
                          "a2a_task_id": task_id, "input": kwargs, "status": "error" if error else "success",
                          "sql_text": sql_text, "row_count": row_count, "duration_ms": ms,
                          "error_message": error[:1000] if error else None, "source_ids": source_ids,
                          **({"prompt": data["prompt"]} if isinstance((data or {}).get("prompt"), dict) else {})})
            done = (f"{label} - failed, retrying" if error else
                    f"{label} - {row_count} rows" if row_count is not None else f"{label} - done")
            await updater.update_status(TaskState.TASK_STATE_WORKING, updater.new_agent_message(
                [new_text_part(done)],
                metadata={"event": "tool_result", "step_id": step_id, "tool": tool.name, "tool_title": title,
                          "status": "error" if error else "success", "row_count": row_count,
                          "source_ids": source_ids, "duration_ms": ms, "error": (error or "")[:300]}))
            if data is None:
                return None, raw
            obs.annotate({"source_ids": ",".join(source_ids), "row_count": row_count})
            return _summarise_for_llm(data), None

        return StructuredTool.from_function(coroutine=run, name=tool.name, description=tool.description,
                                            args_schema=tool.args_schema)


def serve(spec: Specialist) -> None:
    serve_agent(spec, SpecialistExecutor(spec))


def serve_agent(spec: Specialist, executor: AgentExecutor) -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format=f"[{spec.key}] %(levelname)s %(message)s")
    obs.init_tracing(f"a2a-{spec.key}")
    card = spec.card()
    handler = DefaultRequestHandler(agent_executor=executor, task_store=InMemoryTaskStore(), agent_card=card)
    app = Starlette(routes=[*create_agent_card_routes(card), *create_jsonrpc_routes(handler, rpc_url="/")])
    # Agent cards stay public (discovery); task endpoints need the internal service token.
    uvicorn.run(InternalAuthMiddleware(app, public_paths=(CARD_PATH,)), host="127.0.0.1", port=spec.port,
                log_level="warning")
