"""One chat turn, end to end.

    POST /messages ─► lock conversation ─► load context (Redis, or rehydrate from Postgres)
                  ─► persist user message ─► placeholder assistant message (status=streaming)
                  ─► Copilot orchestrator (LangGraph -> A2A agents -> MCP tools)   ── SSE events ─►
                  ─► persist final message + citations + tool-call audit ─► update Redis window
                  ─► auto-title on the first exchange ─► release lock

Each turn is one MLflow trace (root span `chat_turn`; see observability.py). Its id is saved on the
assistant message as metadata.trace_id, which links the admin screen and feedback to the trace.

The turn runs as a background task feeding a queue; the SSE response only *observes* it. If the
browser disconnects mid-answer the turn still completes and is saved (as ChatGPT and Claude do).
"""

from __future__ import annotations

import asyncio
import json
import re
import logging
import time
from collections.abc import AsyncIterator

from retail_insights_copilot import observability as obs
from retail_insights_copilot.chat.context_cache import ConversationContext
from retail_insights_copilot.chat.repository import ChatRepository
from retail_insights_copilot.config import settings
from retail_insights_copilot.copilot.orchestrator import Copilot
from retail_insights_copilot.llm import async_openai_client

log = logging.getLogger("chat")
HEARTBEAT_SECONDS = 15


class TurnRejected(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def clean_title(raw: str) -> str:
    """A title is one short plain line: drop code fences/blocks and anything after them, quotes, markdown."""
    t = raw.split("```", 1)[0].strip().splitlines()[0] if raw.strip() else ""
    t = re.sub(r"[`*_#>\"]", "", t).strip(" .:-")
    return t[:80]


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


class ChatService:
    def __init__(self, repo: ChatRepository, context: ConversationContext, copilot: Copilot):
        self.repo, self.context, self.copilot = repo, context, copilot
        self._tasks: set[asyncio.Task] = set()

    async def start_turn(self, user: dict, conversation_id: str, text: str,
                         parent_message_id: str | None = None) -> AsyncIterator[str]:
        """Validate synchronously (so HTTP errors are real status codes), then stream."""
        text = (text or "").strip()
        if not text:
            raise TurnRejected(422, "Message is empty.")
        if len(text) > 8000:
            raise TurnRejected(413, "Message is too long (max 8,000 characters).")
        conv = await self.repo.get_conversation(conversation_id, user["user_id"])
        if not conv or conv["status"] != "active":
            raise TurnRejected(404, "Conversation not found.")
        lock = await self.context.acquire(conversation_id)
        if not lock:
            raise TurnRejected(409, "A reply is already being generated in this conversation.")

        queue: asyncio.Queue = asyncio.Queue()

        async def emit(event: str, data: dict) -> None:
            await queue.put((event, data))

        task = asyncio.create_task(self._run(user, conv, text, parent_message_id, emit, lock))
        self._tasks.add(task)
        task.add_done_callback(lambda t: (self._tasks.discard(t), queue.put_nowait(None)))
        return self._stream(queue)

    async def _stream(self, queue: asyncio.Queue) -> AsyncIterator[str]:
        yield ": connected\n\n"
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
            except TimeoutError:
                yield ": ping\n\n"           # keeps proxies from closing an idle stream
                continue
            if item is None:
                return
            yield sse(*item)

    async def _run(self, user: dict, conv: dict, text: str, parent_message_id: str | None, emit, lock: str) -> None:
        cid, persona = conv["conversation_id"], conv["persona_code"]
        with obs.span("chat_turn", "AGENT", inputs={"question": text},
                      attributes={"conversation_id": cid, "user.username": user["username"], "user.persona": persona,
                                  "user.stores": ",".join(s["store_id"] for s in user["stores"])}) as root:
            obs.tag_trace(session_id=cid, user=user["username"], request_preview=text[:300],
                          tags={"persona": persona, "conversation_id": cid, "user_id": user["user_id"]})
            await self._turn(user, conv, text, parent_message_id, emit, lock, root)

    async def _turn(self, user: dict, conv: dict, text: str, parent_message_id: str | None, emit, lock: str,
                    root) -> None:
        cid, persona = conv["conversation_id"], conv["persona_code"]
        t0 = time.perf_counter()
        assistant = None
        try:
            # Where does the new message attach? Default: the active leaf. A dangling user message
            # (previous turn crashed before replying) is replaced by a sibling, not followed.
            parent = parent_message_id or conv["current_leaf_message_id"]
            if not parent_message_id and conv.get("leaf_role") == "user":
                parent = conv["leaf_parent_id"]

            window = await self.context.load(cid, parent)
            user_msg = await self.repo.insert_message(cid, parent, "user", [{"type": "text", "text": text}])
            await self.context.append(cid, {"id": user_msg["message_id"], "role": "user", "text": text},
                                      user_msg["message_id"])
            assistant = await self.repo.insert_message(
                cid, user_msg["message_id"], "assistant", [], status="streaming", model=settings().llm_model,
                metadata={"context_source": window.source, "context_messages": len(window.messages),
                          **({"trace_id": root.trace_id} if root.trace_id else {})})
            obs.tag_trace(tags={"message_id": assistant["message_id"]})
            await emit("turn.started", {"conversation_id": cid, "user_message": user_msg,
                                        "assistant_message_id": assistant["message_id"],
                                        "context": {"source": window.source, "messages": len(window.messages),
                                                    "window": settings().chat_context_messages}})

            result = await self.copilot.run(
                system_prompt=window.system_prompt, history=window.messages, question=text,
                user={"user_id": user["user_id"], "persona": persona, "display_name": user["display_name"],
                      "stores": [s["store_id"] for s in user["stores"]]},
                conversation_id=cid, message_id=assistant["message_id"], emit=emit)

            content = [*result.blocks, {"type": "text", "text": result.answer}, *result.charts,
                       *({"type": "citation", **c} for c in result.citations)]
            agents = sorted({t["agent_name"] for t in result.tool_calls if t.get("agent_name") != "copilot"})
            final = await self.repo.complete_message(
                assistant["message_id"], content, status="complete", model=result.model,
                stop_reason=result.stop_reason, usage=result.usage, latency_ms=int((time.perf_counter() - t0) * 1000),
                metadata={"agents": agents, "llm_calls": result.usage.get("llm_calls", 0),
                          "citations": len(result.citations), "charts": len(result.charts)})
            await self.repo.insert_tool_calls(assistant["message_id"], result.tool_calls)
            root.set_outputs({"answer": result.answer, "stop_reason": result.stop_reason, "agents": agents,
                              "sources": [c["id"] for c in result.citations],
                              "cited": [c["id"] for c in result.citations if c.get("cited")],
                              "charts": [c.get("title") for c in result.charts], "usage": result.usage})
            obs.tag_trace(response_preview=result.answer[:300])
            await self.context.append(cid, {"id": final["message_id"], "role": "assistant", "text": result.answer},
                                      final["message_id"])
            await emit("answer.completed", {"message": final})

            if not conv.get("title"):
                title = await self._title(text, result.answer)
                await self.repo.set_title(cid, title)
                await emit("conversation.title", {"conversation_id": cid, "title": title})
        except Exception as e:  # noqa: BLE001
            log.exception("turn failed in conversation %s", cid)
            obs.fail(root, e)
            if assistant:
                await self.repo.complete_message(
                    assistant["message_id"],
                    [{"type": "text", "text": "Sorry, something went wrong while answering. Please try again."}],
                    status="error", model=settings().llm_model, stop_reason="error", usage={},
                    latency_ms=int((time.perf_counter() - t0) * 1000), metadata={},
                    error={"type": type(e).__name__, "message": str(e)[:1000]})
            await emit("error", {"message": "Something went wrong while answering. Please try again.",
                                 "type": type(e).__name__})
        finally:
            await self.context.release(cid, lock)
            await emit("done", {"conversation_id": cid})

    async def _title(self, question: str, answer: str) -> str:
        try:
            r = await async_openai_client().chat.completions.create(
                model=settings().llm_model, max_tokens=20, temperature=0,
                messages=[{"role": "system", "content": "Write a 3-6 word title for this chat. No quotes, no "
                                                        "trailing punctuation. Title case."},
                          {"role": "user", "content": f"Question: {question}\nAnswer: {answer[:600]}"}])
            return clean_title(r.choices[0].message.content or "") or question[:60]
        except Exception:  # noqa: BLE001
            return question[:60]
