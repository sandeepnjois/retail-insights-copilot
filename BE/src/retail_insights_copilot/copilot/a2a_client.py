"""A2A client side: discover specialist agents by their cards and talk to them with streaming.

Each specialist becomes one LangGraph tool for the orchestrator (ask_data_analyst, ...). While a
specialist works, its A2A status updates arrive over SSE and are relayed to the user's browser
as live "agent steps".

Stop: when the user stops a turn, the orchestrator's call is cancelled. Closing the stream alone would leave the
agent running (A2A tasks outlive their stream), so `ask` sends `tasks/cancel` for its task and collects the tool
calls the agent had already made (for the audit) before the cancellation continues.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import get_data_parts, get_message_text, get_text_parts, new_text_message
from a2a.types import AgentCard, CancelTaskRequest, Role, SendMessageRequest, TaskState
from google.protobuf.json_format import MessageToDict

from retail_insights_copilot.config import settings

log = logging.getLogger("copilot.a2a")
Emit = Callable[[str, dict], Awaitable[None]]


def unfloat(v):
    """A2A data parts travel as protobuf Struct, which turns every int into a float. Undo that."""
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, dict):
        return {k: unfloat(x) for k, x in v.items()}
    if isinstance(v, list):
        return [unfloat(x) for x in v]
    return v


@dataclass
class AgentReply:
    agent: str
    state: str
    text: str
    data: dict = field(default_factory=dict)
    task_id: str = ""


class RemoteAgent:
    """One discovered A2A agent (card + client). Safe to share across turns."""

    def __init__(self, key: str, card: AgentCard, client):
        self.key, self.card, self.client = key, card, client

    @property
    def tool_name(self) -> str:
        return f"ask_{self.key}"

    async def ask(self, question: str, metadata: dict, emit: Emit, parent_step: str,
                  interrupted: list[dict] | None = None) -> AgentReply:
        """Send the request and stream the agent's progress. If this call is cancelled (the user stopped the
        turn), the agent's task is cancelled too and the tool calls it had made are added to `interrupted`."""
        call: dict = {}                      # per call: this agent object is shared by concurrent turns
        try:
            return await self._ask(question, metadata, emit, parent_step, call)
        except asyncio.CancelledError:
            if call.get("task_id"):
                trace = await self.stop(call["task_id"])
                if interrupted is not None:
                    interrupted.extend(trace)
            raise

    async def stop(self, task_id: str, timeout: float = 3) -> list[dict]:
        """Cancel the agent's task (A2A tasks/cancel). Returns the tool calls the agent reported having made."""
        try:
            task = await asyncio.wait_for(self.client.cancel_task(CancelTaskRequest(id=task_id)), timeout)
        except Exception as e:  # noqa: BLE001 - it may have just finished; stopping must not fail
            log.info("cancel of %s task %s: %s", self.key, task_id, e)
            return []
        meta = MessageToDict(task.status.message.metadata) if task.status.HasField("message") else {}
        log.info("cancelled %s task %s", self.key, task_id)
        return [t for t in unfloat(meta.get("tool_trace") or []) if isinstance(t, dict)]

    async def _ask(self, question: str, metadata: dict, emit: Emit, parent_step: str, call: dict) -> AgentReply:
        msg = new_text_message(question, role=Role.ROLE_USER)
        msg.metadata.update(metadata)
        task_id, state, texts, data, status_text = "", "unknown", [], {}, ""
        async for event in self.client.send_message(SendMessageRequest(message=msg)):
            if event.HasField("task"):
                task_id = call["task_id"] = event.task.id
                state = TaskState.Name(event.task.status.state)
            elif event.HasField("status_update"):
                su = event.status_update
                call.setdefault("task_id", su.task_id)
                state = TaskState.Name(su.status.state)
                status_text = get_message_text(su.status.message) if su.status.HasField("message") else ""
                meta = MessageToDict(su.status.message.metadata) if su.status.HasField("message") else {}
                kind = meta.get("event")
                if kind == "tool_call":
                    await emit("agent.step", {"id": meta["step_id"], "parent_id": parent_step, "agent": self.key,
                                              "kind": "tool_call", "tool": meta.get("tool"),
                                              "tool_title": meta.get("tool_title"), "label": status_text,
                                              "input": meta.get("input", {}), "status": "running"})
                elif kind == "tool_result":
                    await emit("agent.step", {"id": meta["step_id"], "parent_id": parent_step, "agent": self.key,
                                              "kind": "tool_call", "tool": meta.get("tool"),
                                              "tool_title": meta.get("tool_title"), "label": status_text,
                                              "status": "error" if meta.get("status") == "error" else "done",
                                              "row_count": meta.get("row_count"),
                                              "source_ids": meta.get("source_ids", []),
                                              "duration_ms": meta.get("duration_ms")})
            elif event.HasField("artifact_update"):
                parts = event.artifact_update.artifact.parts
                texts += get_text_parts(parts)
                for d in get_data_parts(parts):
                    if isinstance(d, dict):
                        data.update(unfloat(d))
        state = state.removeprefix("TASK_STATE_").lower()
        text = "\n".join(texts).strip() or status_text
        return AgentReply(self.key, state, text, data, task_id)


class AgentDirectory:
    """Discovers the specialist agents from their Agent Cards (lazily, with retry)."""

    def __init__(self, urls: dict[str, str]):
        self.urls = urls
        self.agents: dict[str, RemoteAgent] = {}
        self._http = httpx.AsyncClient(headers={"Authorization": f"Bearer {settings().internal_token}"},
                                       timeout=httpx.Timeout(240, connect=5))

    async def get(self, key: str) -> RemoteAgent:
        if key not in self.agents:
            async with httpx.AsyncClient(timeout=5) as h:
                card = await A2ACardResolver(h, self.urls[key]).get_agent_card()
            client = await create_client(card, client_config=ClientConfig(streaming=True, httpx_client=self._http))
            self.agents[key] = RemoteAgent(key, card, client)
            log.info("discovered A2A agent %s at %s", card.name, self.urls[key])
        return self.agents[key]

    async def all(self) -> list[RemoteAgent]:
        out = []
        for key in self.urls:
            try:
                out.append(await self.get(key))
            except Exception as e:  # noqa: BLE001 - an unavailable agent shouldn't take the copilot down
                log.warning("A2A agent %s unavailable: %s", key, e)
        return out

    async def close(self) -> None:
        for a in self.agents.values():
            await a.client.close()
        await self._http.aclose()
