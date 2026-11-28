"""A2A specialist agent = Agent Card + an LLM-driven LangGraph loop over MCP tools.

    orchestrator ──A2A SendMessage (stream)──► SpecialistExecutor
                                                   │ 1. read user context from message metadata
                                                   │ 2. open an MCP session (user identity in headers)
                                                   │ 3. LangGraph: agent ⇄ tools, the LLM decides
                                                   │    every tool call -> A2A status update (SSE)
                                                   ▼ 4. artifact: findings text + data (citations, trace)

There is no fixed workflow: the graph is just "think -> maybe call tools -> think", and the
model chooses which MCP tools to call, in what order, and when it has enough to answer.
"""

from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import date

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
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from starlette.applications import Starlette

from retail_insights_copilot.agents.citations import CitationCollector
from retail_insights_copilot.config import settings
from retail_insights_copilot.llm import chat_model
from retail_insights_copilot.security.scope import InternalAuthMiddleware, internal_headers

log = logging.getLogger("a2a")
MAX_ROWS_TO_LLM = 120
MAX_ROWS_KEPT = 500          # rows kept with a citation (charts, CSV download)


def _result_of(tool: str, data: dict) -> dict | None:
    """The tabular result behind a data citation, normalised to {columns, rows, truncated}."""
    rows = (data.get("rows") if tool == "run_sql" else data.get("by_store") if tool == "run_kpi"
            else data.get("weeks") if tool == "run_kpi_by_week" else None)
    if not rows:
        return None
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
    system_prompt: str           # format fields: display_name, persona, stores, today
    citation_prefix: str         # D / S
    skills: list[AgentSkill] = field(default_factory=list)
    labels: dict = field(default_factory=dict)  # tool name -> callable(args) -> progress label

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
        try:
            answer, payload = await self._run(question, meta, updater, task.id)
            await updater.add_artifact([new_text_part(answer), new_data_part(payload)], name="findings")
            await updater.complete()
        except Exception as e:  # noqa: BLE001 - report failure as a task state, the caller decides
            log.exception("%s failed", self.spec.key)
            await updater.failed(updater.new_agent_message(
                [new_text_part(f"{self.spec.name} could not complete the request: {e}")],
                metadata={"event": "failed", "error": str(e)[:500]}))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError

    async def _run(self, question: str, meta: dict, updater: TaskUpdater, task_id: str) -> tuple[str, dict]:
        user = meta.get("user") or {}
        if not user.get("user_id") or not user.get("persona"):
            raise PermissionError("missing user context")
        collector = CitationCollector(self.spec.citation_prefix, int(meta.get("citation_start", 1)))
        trace: list[dict] = []
        headers = internal_headers(user["user_id"], user["persona"], meta.get("conversation_id", ""),
                                   meta.get("message_id", ""))
        client = MultiServerMCPClient({self.spec.key: {"transport": "streamable_http", "url": self.spec.mcp_url,
                                                       "headers": headers}})
        system = self.spec.system_prompt.format(
            display_name=user.get("display_name", "the user"), persona=user["persona"].replace("_", " "),
            stores=", ".join(user.get("stores", [])) or "none", today=meta.get("today", date.today().isoformat()))

        async with client.session(self.spec.key) as session:
            tools = [self._wrap(t, collector, trace, updater, task_id) for t in await load_mcp_tools(session)]
            model = chat_model().bind_tools(tools)

            async def agent(state: MessagesState):
                return {"messages": [await model.ainvoke(state["messages"])]}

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
        return answer, {"agent": self.spec.key, "citations": collector.items, "tool_trace": trace,
                        "usage": usage, "model": settings().llm_model}

    def _wrap(self, tool, collector: CitationCollector, trace: list, updater: TaskUpdater, task_id: str):
        """Wrap an MCP tool: stream progress over A2A, register citations, record an audit trace."""
        spec = self.spec

        async def run(**kwargs):
            step_id = f"{spec.key}-{uuid.uuid4().hex[:8]}"
            label = spec.labels.get(tool.name, lambda a: tool.name.replace("_", " "))(kwargs)
            await updater.update_status(TaskState.TASK_STATE_WORKING, updater.new_agent_message(
                [new_text_part(label)],
                metadata={"event": "tool_call", "step_id": step_id, "tool": tool.name, "label": label,
                          "input": json.loads(json.dumps(kwargs, default=str))}))
            t0 = time.perf_counter()
            raw = _text_of(await tool.ainvoke(kwargs))
            ms = int((time.perf_counter() - t0) * 1000)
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
                    if "citation" in r:
                        r["source_id"] = collector.add(r["citation"], spec.key)
                        source_ids.append(r["source_id"])
                if "row_count" in data:
                    row_count = data["row_count"]
            trace.append({"tool_use_id": step_id, "tool_name": tool.name, "agent_name": spec.key,
                          "a2a_task_id": task_id, "input": kwargs, "status": "error" if error else "success",
                          "sql_text": sql_text, "row_count": row_count, "duration_ms": ms,
                          "error_message": error[:1000] if error else None, "source_ids": source_ids})
            done = (f"{label} - failed, retrying" if error else
                    f"{label} - {row_count} rows" if row_count is not None else f"{label} - done")
            await updater.update_status(TaskState.TASK_STATE_WORKING, updater.new_agent_message(
                [new_text_part(done)],
                metadata={"event": "tool_result", "step_id": step_id, "tool": tool.name,
                          "status": "error" if error else "success", "row_count": row_count,
                          "source_ids": source_ids, "duration_ms": ms, "error": (error or "")[:300]}))
            return json.dumps(_summarise_for_llm(data), default=str) if data is not None else raw

        return StructuredTool.from_function(coroutine=run, name=tool.name, description=tool.description,
                                            args_schema=tool.args_schema)


def serve(spec: Specialist) -> None:
    serve_agent(spec, SpecialistExecutor(spec))


def serve_agent(spec: Specialist, executor: AgentExecutor) -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format=f"[{spec.key}] %(levelname)s %(message)s")
    card = spec.card()
    handler = DefaultRequestHandler(agent_executor=executor, task_store=InMemoryTaskStore(), agent_card=card)
    app = Starlette(routes=[*create_agent_card_routes(card), *create_jsonrpc_routes(handler, rpc_url="/")])
    # Agent cards stay public (discovery); task endpoints need the internal service token.
    uvicorn.run(InternalAuthMiddleware(app, public_paths=(CARD_PATH,)), host="127.0.0.1", port=spec.port,
                log_level="warning")
