"""One chat turn, end to end.

    POST /messages ─► lock conversation ─► load context (Redis, or rehydrate from Postgres)
                  ─► session context: the user's prompt variables (Redis; rebuilt if expired)
                  ─► persist user message ─► placeholder assistant message (status=streaming)
                  ─► first question of a chat: answer cache lookup ── hit ─► copy that answer, done (no LLM calls)
                  ─► Copilot orchestrator (LangGraph -> A2A agents -> MCP tools)   ── SSE events ─►
                  ─► persist final message + citations + tool-call audit ─► update Redis window
                  ─► release lock ─► auto-title (first exchange) + 1-3 follow-up suggestions, in parallel

Each turn is one MLflow trace (root span `chat_turn`; see observability.py). Its id is saved on the
assistant message as metadata.trace_id, which links the admin screen and feedback to the trace.
The registry prompt versions every agent used are saved as metadata.prompts and linked to the trace.

The turn runs as a background task feeding a queue; the SSE response only *observes* it. If the
browser disconnects mid-answer the turn still completes and is saved (as ChatGPT and Claude do).

Stop: POST /api/conversations/{id}/stop cancels the answering part of the turn (waiting for files, the orchestrator
and its agents; A2A agents get `tasks/cancel`). It works on whichever API worker receives it: the worker running the
turn cancels it directly, others set a short-lived Redis flag that the turn watches. A stopped turn is saved as
status `cancelled` with the text streamed so far, the sources and charts that had arrived, the tool-call audit of
everything that ran, and the tokens used (charged). The SSE stream ends with `turn.cancelled`. Once the answer is
saved (title and suggestions still running), there is nothing left to stop.

Steer: POST /api/conversations/{id}/steer adds a note to the turn being generated ("only footwear", "per week").
Like Stop it reaches the turn on any API worker: the worker running it appends to the turn's inbox directly, others
push to a short-lived Redis list that the turn watches. The orchestrator takes the notes before its next step
(`steer.applied` tells the browser which ones it took); a note that arrives too late is not applied, and the browser
sends it as the next question instead. A steered answer is saved with its notes (metadata.steering) and is never
reused from the answer cache.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator

from insights_copilot import observability as obs
from insights_copilot.accounts.credits import CreditService
from insights_copilot.chat.answer_cache import AnswerCache, CacheHit, Probe, cache_meta
from insights_copilot.chat.assist import follow_ups
from insights_copilot.chat.context_cache import (
    ConversationContext,
    message_sources,
    stopped_text,
)
from insights_copilot.chat.repository import ChatRepository
from insights_copilot.config import settings
from insights_copilot.copilot.orchestrator import (
    Copilot,
    TurnCancelled,
    TurnResult,
    finish_partial,
)
from insights_copilot.llm import (
    active_model,
    async_openai_client,
    resolve_model,
    use_model,
)
from insights_copilot.prompts.registry import registry
from insights_copilot.prompts.session import SessionContextStore, prompt_vars
from insights_copilot.typography import no_em_dash, scrub
from insights_copilot.uploads.repository import UploadRepository

log = logging.getLogger("chat")
HEARTBEAT_SECONDS = 15
STOP_POLL_SECONDS = 0.5                # how often a running turn checks for a stop sent to another API worker
STEER_MAX_CHARS = 2000                 # a steering note is a short instruction, not a document
ATTACHMENT_WAIT_SECONDS = 120          # a file sent while still processing: wait this long for it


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
    """Every event the user sees goes out here, so the house style (no em dashes) is applied here."""
    return f"event: {event}\ndata: {json.dumps(scrub(data), default=str)}\n\n"


class ChatService:
    def __init__(self, repo: ChatRepository, context: ConversationContext, copilot: Copilot,
                 uploads: UploadRepository, sessions: SessionContextStore, credits: CreditService | None = None,
                 cache: AnswerCache | None = None):
        self.repo, self.context, self.copilot, self.uploads = repo, context, copilot, uploads
        self.sessions, self.credits, self.cache = sessions, credits, cache
        self._tasks: set[asyncio.Task] = set()
        self._answering: dict[str, asyncio.Task] = {}     # conversation id -> the cancellable part of its turn
        self._steering: dict[str, list[str]] = {}          # conversation id -> notes waiting for its running turn

    def _metered(self, user: dict) -> bool:
        """Charge and limit this caller? Not for unmetered script sessions (chat_cli, eval runs)."""
        return self.credits is not None and user.get("metered", True)

    async def _check_attachments(self, user: dict, conversation_id: str, ids: list[str]) -> list[dict]:
        ids = list(dict.fromkeys(ids))
        if not ids:
            return []
        files = {f["upload_id"]: f for f in await self.uploads.owned(ids, user["user_id"])}
        if missing := [i for i in ids if i not in files]:
            raise TurnRejected(422, f"Attachment not found: {missing[0]}. Upload it again.")
        if failed := [f for f in files.values() if f["status"] == "failed"]:
            raise TurnRejected(422, f"“{failed[0]['filename']}” couldn't be processed: {failed[0].get('error') or 'error'}")
        attached = {f["upload_id"] for f in await self.uploads.for_conversation(conversation_id, user["user_id"])}
        if len(attached | set(ids)) > settings().uploads_per_conversation:
            raise TurnRejected(422, f"A chat can use at most {settings().uploads_per_conversation} files.")
        return [files[i] for i in ids]

    async def start_turn(self, user: dict, conversation_id: str, text: str,
                         parent_message_id: str | None = None, attachment_ids: list[str] | None = None,
                         trace_experiment_id: str | None = None, cache_mode: str = "use",
                         model: str | None = None) -> AsyncIterator[str]:
        """Validate synchronously (so HTTP errors are real status codes), then stream.
        `model`: a chat model for this message (one of the offered models); without it the user's setting (Settings >
        Answers), then LLM_MODEL_ID. Every agent answers the turn with it.
        `trace_experiment_id`: MLflow experiment for this turn's trace (eval runs); default MLFLOW_EXPERIMENT.
        `cache_mode`: use (reuse a cached answer if there is one) | refresh (answer anew and replace it) | off."""
        model_asked = bool(model)
        text = (text or "").strip()
        if not text:
            raise TurnRejected(422, "Message is empty.")
        if len(text) > 8000:
            raise TurnRejected(413, "Message is too long (max 8,000 characters).")
        try:
            model = resolve_model(model)
        except ValueError as e:
            raise TurnRejected(422, str(e)) from None
        if not model_asked and user.get("chat_model"):           # the person's setting
            try:
                model = resolve_model(user["chat_model"])
            except ValueError:
                log.warning("chat model %s is no longer offered; using the default", user["chat_model"])
        conv = await self.repo.get_conversation(conversation_id, user["user_id"])
        if not conv or conv["status"] != "active":
            raise TurnRejected(404, "Conversation not found.")
        if self._metered(user) and (bal := await self.credits.balance(user["user_id"])).exhausted:
            raise TurnRejected(402, f"You've used today's {bal.limit_credits:g} credits. They refill at midnight.")
        attachments = await self._check_attachments(user, conversation_id, attachment_ids or [])
        lock = await self.context.acquire(conversation_id)
        if not lock:
            raise TurnRejected(409, "A reply is already being generated in this conversation.")
        await self.context.clear_stop(conversation_id)      # a stop meant for an earlier turn
        await self.context.clear_steers(conversation_id)    # notes meant for an earlier turn

        queue: asyncio.Queue = asyncio.Queue()

        async def emit(event: str, data: dict) -> None:
            await queue.put((event, data))

        task = asyncio.create_task(self._run(user, conv, text, parent_message_id, attachments, emit, lock,
                                             trace_experiment_id, cache_mode, model))
        self._tasks.add(task)
        task.add_done_callback(lambda t: (self._tasks.discard(t), queue.put_nowait(None)))
        return self._stream(queue)

    async def stop_turn(self, user: dict, conversation_id: str) -> None:
        """Stop the turn being generated in this conversation (Stop button)."""
        if not await self.repo.get_conversation(conversation_id, user["user_id"]):
            raise TurnRejected(404, "Conversation not found.")
        if task := self._answering.get(conversation_id):      # running here
            task.cancel()
            return
        if not await self.context.running(conversation_id):
            raise TurnRejected(409, "Nothing is being generated in this conversation.")
        await self.context.request_stop(conversation_id)      # running on another worker, or about to start

    async def steer_turn(self, user: dict, conversation_id: str, text: str) -> None:
        """Add a note to the turn being generated in this conversation (the composer's Steer option)."""
        text = (text or "").strip()
        if not text:
            raise TurnRejected(422, "The note is empty.")
        if len(text) > STEER_MAX_CHARS:
            raise TurnRejected(413, f"The note is too long (max {STEER_MAX_CHARS:,} characters).")
        if not await self.repo.get_conversation(conversation_id, user["user_id"]):
            raise TurnRejected(404, "Conversation not found.")
        if (inbox := self._steering.get(conversation_id)) is not None:     # running here
            inbox.append(text)
            return
        if not await self.context.running(conversation_id):
            raise TurnRejected(409, "Nothing is being generated in this conversation.")
        await self.context.push_steer(conversation_id, text)           # running on another worker

    async def _watch_steer(self, cid: str, work: asyncio.Task, inbox: list[str]) -> None:
        """Move notes sent through Redis (from another API worker) into the running turn's inbox."""
        while not work.done():
            try:
                inbox.extend(await self.context.take_steers(cid))
            except Exception as e:  # noqa: BLE001 - Redis hiccup: keep watching
                log.warning("steer watch failed for %s: %s", cid, e)
            await asyncio.sleep(STOP_POLL_SECONDS)

    async def _watch_stop(self, cid: str, work: asyncio.Task) -> None:
        """Cancel `work` when a stop for this conversation arrives through Redis (from another API worker)."""
        while not work.done():
            try:
                if await self.context.take_stop(cid):
                    work.cancel()
                    return
            except Exception as e:  # noqa: BLE001 - Redis hiccup: keep watching
                log.warning("stop watch failed for %s: %s", cid, e)
            await asyncio.sleep(STOP_POLL_SECONDS)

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

    async def _run(self, user: dict, conv: dict, text: str, parent_message_id: str | None, attachments: list[dict],
                   emit, lock: str, trace_experiment_id: str | None = None, cache_mode: str = "use",
                   model: str | None = None) -> None:
        cid, persona = conv["conversation_id"], conv["persona_code"]
        with use_model(model) as chosen, obs.span(
                "chat_turn", "AGENT", inputs={"question": text}, experiment_id=trace_experiment_id,
                attributes={"conversation_id": cid, "user.username": user["username"], "user.persona": persona,
                            "user.scope": ",".join(s["id"] for s in user["scope"]),
                            "attachments": len(attachments), "llm.model": chosen}) as root:
            obs.tag_trace(session_id=cid, user=user["username"], request_preview=text[:300],
                          tags={"persona": persona, "conversation_id": cid, "user_id": user["user_id"]})
            await self._turn(user, conv, text, parent_message_id, attachments, emit, lock, root, cache_mode)

    async def _wait_ready(self, files: list[dict], emit) -> None:
        """Files sent while still processing: wait (bounded) so this turn can already use them."""
        ids = [f["upload_id"] for f in files if f["status"] == "processing"]
        if not ids:
            return
        step = f"copilot-files-{ids[0][:8]}"
        await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "running",
                                  "target": "document_analyst", "label": "Reading your files",
                                  "detail": "Processing " + ", ".join(f["filename"] for f in files if f["upload_id"] in ids)})
        deadline = time.monotonic() + ATTACHMENT_WAIT_SECONDS
        while time.monotonic() < deadline:
            if all(st != "processing" for st in (await self.uploads.statuses(ids)).values()):
                break
            await asyncio.sleep(0.5)
        await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "done",
                                  "target": "document_analyst", "label": "Files ready"})

    async def _turn(self, user: dict, conv: dict, text: str, parent_message_id: str | None, attachments: list[dict],
                    emit, lock: str, root, cache_mode: str = "use") -> None:
        cid, persona = conv["conversation_id"], conv["persona_code"]
        t0 = time.perf_counter()
        assistant = None
        inbox: list[str] = []                   # steering notes for this turn (steer_turn appends)
        self._steering[cid] = inbox
        try:
            # Where does the new message attach? Default: the active leaf. A dangling user message
            # (previous turn crashed before replying) is replaced by a sibling, not followed.
            parent = parent_message_id or conv["current_leaf_message_id"]
            if not parent_message_id and conv.get("leaf_role") == "user":
                parent = conv["leaf_parent_id"]

            window = await self.context.load(cid, parent)
            blocks = [{"type": "text", "text": text}] + [
                {"type": "attachment", "upload_id": f["upload_id"], "filename": f["filename"], "doc_kind": f["doc_kind"],
                 "size_bytes": f["size_bytes"]} for f in attachments]
            user_msg = await self.repo.insert_message(cid, parent, "user", blocks)
            if attachments:
                await self.uploads.attach(cid, [f["upload_id"] for f in attachments], user_msg["message_id"])
            await self.context.append(cid, {"id": user_msg["message_id"], "role": "user", "text": text},
                                      user_msg["message_id"])
            assistant = await self.repo.insert_message(
                cid, user_msg["message_id"], "assistant", [], status="streaming", model=active_model(),
                metadata={"context_source": window.source, "context_messages": len(window.messages),
                          **({"trace_id": root.trace_id} if root.trace_id else {})})
            obs.tag_trace(tags={"message_id": assistant["message_id"]})
            await emit("turn.started", {"conversation_id": cid, "user_message": user_msg,
                                        "assistant_message_id": assistant["message_id"],
                                        "context": {"source": window.source, "messages": len(window.messages),
                                                    "window": settings().chat_context_messages}})

            # The first question of a chat, without files, can come from the answer cache (follow-ups never do:
            # their meaning depends on the conversation)
            probe = None
            if (self.cache and self.cache.enabled and cache_mode != "off" and not window.messages and not attachments):
                probe = await self._probe(user, persona, text, root)
            if probe and cache_mode == "use" and (hit := await self._lookup(probe, user, root)):
                await self._serve_cached(user, conv, text, assistant, hit, emit, lock, root, t0)
                return

            streamed: list[str] = []            # the answer text the user has seen so far (kept if they stop)

            async def emit_live(event: str, data: dict) -> None:
                if event == "answer.delta":
                    streamed.append(data.get("text", ""))
                elif event == "answer.reset":
                    streamed.clear()
                await emit(event, data)

            async def answer() -> tuple[dict, list[dict], TurnResult]:
                await self._wait_ready(attachments, emit_live)
                session, session_source = await self.sessions.get(user, persona)
                root.set_attributes({"session_context": session_source})
                documents = [d for d in await self.uploads.for_conversation(cid, user["user_id"])
                             if d["status"] in ("ready", "processing")]
                if documents:
                    root.set_attributes({"documents": ",".join(d["filename"] for d in documents)})
                result = await self.copilot.run(
                    session=session, history=window.messages, question=text,
                    user={"user_id": user["user_id"], "persona": persona, "display_name": user["display_name"],
                          "scope": [s["id"] for s in user["scope"]]},
                    conversation_id=cid, message_id=assistant["message_id"], emit=emit_live, documents=documents,
                    steer=inbox)
                return session, documents, result

            work = asyncio.create_task(answer())
            self._answering[cid] = work
            watch = asyncio.create_task(self._watch_stop(cid, work))
            steer_watch = asyncio.create_task(self._watch_steer(cid, work, inbox))
            try:
                session, documents, result = await work
            except (TurnCancelled, asyncio.CancelledError) as e:
                if asyncio.current_task().cancelling():        # the server is shutting down, not a Stop
                    raise
                await self._save_stopped(user, cid, assistant, "".join(streamed),
                                         e.partial if isinstance(e, TurnCancelled) else None, emit, root, t0)
                if not conv.get("title"):       # a stopped first turn is titled from the question (no LLM call)
                    t = clean_title(text) or text[:60]
                    await self.repo.set_title(cid, t)
                    await emit("conversation.title", {"conversation_id": cid, "title": t})
                return
            finally:
                self._answering.pop(cid, None)
                if self._steering.get(cid) is inbox:  # the answer is written: later notes go to the next question
                    self._steering.pop(cid)
                watch.cancel()
                steer_watch.cancel()

            result.answer, result.charts, result.citations = (           # house style: no em dashes
                no_em_dash(result.answer), scrub(result.charts), scrub(result.citations))
            content = [*result.blocks, {"type": "text", "text": result.answer}, *result.charts,
                       *({"type": "file", **f} for f in result.files), *result.alerts,
                       *({"type": "citation", **c} for c in result.citations)]
            agents = sorted({t["agent_name"] for t in result.tool_calls if t.get("agent_name") != "copilot"})
            final = await self.repo.complete_message(
                assistant["message_id"], content, status="complete", model=result.model,
                stop_reason=result.stop_reason, usage=result.usage, latency_ms=int((time.perf_counter() - t0) * 1000),
                metadata={"agents": agents, "llm_calls": result.usage.get("llm_calls", 0),
                          "citations": len(result.citations), "charts": len(result.charts),
                          **({"files": len(result.files)} if result.files else {}),
                          **({"steering": result.steering} if result.steering else {}),
                          **({"alerts": len(result.alerts)} if result.alerts else {}),
                          "prompts": {p["name"]: p["version"] for p in result.prompts}})
            await self.repo.insert_tool_calls(assistant["message_id"], result.tool_calls)
            if self._metered(user):
                cost = await self.credits.charge(user["user_id"], "chat_turn", result.model,
                                                 result.usage.get("input_tokens", 0), result.usage.get("output_tokens", 0),
                                                 assistant["message_id"])
                if result.extra_cost_usd:      # generated images: priced per image by the gateway
                    cost += await self.credits.charge_usd(user["user_id"], "image", settings().image_model,
                                                          result.extra_cost_usd, assistant["message_id"])
                root.set_attributes({"cost_usd": round(cost, 6)})

            async def charge(kind: str):
                async def on_usage(model: str, tin: int, tout: int) -> None:
                    if self._metered(user):
                        await self.credits.charge(user["user_id"], kind, model, tin, tout, final["message_id"])
                return on_usage
            root.set_attributes({"prompts": [f"{p['name']}@{p['version']}" for p in result.prompts]})
            root.set_outputs({"answer": result.answer, "stop_reason": result.stop_reason, "agents": agents,
                              "sources": [c["id"] for c in result.citations],
                              "cited": [c["id"] for c in result.citations if c.get("cited")],
                              "charts": [c.get("title") for c in result.charts], "usage": result.usage})
            obs.tag_trace(response_preview=result.answer[:300])
            await self.context.append(cid, {"id": final["message_id"], "role": "assistant", "text": result.answer,
                                            **({"sources": src} if (src := message_sources(result.citations)) else {})},
                                      final["message_id"])
            await emit("answer.completed", {"message": final})
            # The answer is saved: free the conversation now, so the next question isn't blocked by the extras.
            await self.context.release(cid, lock)

            async def title() -> None:
                t = await self._title(text, result.answer, session, on_usage=await charge("title"))
                await self.repo.set_title(cid, t)
                await emit("conversation.title", {"conversation_id": cid, "title": t})

            async def suggest() -> None:
                # Only after a substantive answer: one built from data, knowledge sections or files. Greetings, thanks,
                # clarifying questions, refusals and failed turns get no suggestions.
                if not result.citations or result.stop_reason == "fallback":
                    root.set_attributes({"suggestions": "skipped: no sources behind the answer"})
                    await emit("suggestions", {"message_id": final["message_id"], "questions": []})
                    return
                earlier = [m["text"] for m in window.messages if m["role"] == "user"][-3:]
                qs, ref = await follow_ups(session=session, question=text, answer=result.answer, documents=documents,
                                           earlier=earlier, on_usage=await charge("suggestions"))
                if qs:
                    await self.repo.merge_metadata(final["message_id"], {
                        "suggestions": qs, **({"suggestions_prompt": f"{ref['name']}@{ref['version']}"} if ref else {})})
                    root.set_attributes({"suggestions": " | ".join(qs)})
                await emit("suggestions", {"message_id": final["message_id"], "questions": qs})

            async def remember() -> None:
                # a substantive, complete first answer becomes reusable (a refresh replaces the entry it refreshed).
                # Not when an agent failed to answer; tool errors inside an agent (a SQL retry, a chart spec fixed
                # after validation) are normal self-correction.
                # Turns that created files aren't reused either: the files belong to this user and this chat. Nor
                # are turns that set or changed alerts: the alert is this user's.
                # Nor are model estimates: an admin may disable or revoke the model, and a replay would bypass that.
                # Nor steered answers: they answer the question plus the notes, not the question alone.
                if not probe or not result.citations or result.files or result.alerts or \
                        result.stop_reason != "end_turn" or result.steering or any(
                        c.get("kind") == "model" for c in result.citations) or any(
                        t.get("status") == "error" and t.get("agent_name") == "copilot" for t in result.tool_calls):
                    return
                try:
                    entry = await self.cache.store(probe, user, persona, final["message_id"], result.model,
                                                   result.prompts, supersede=cache_mode == "refresh")
                    root.set_attributes({"answer_cache": f"stored {entry}"})
                except Exception:
                    log.exception("answer cache store failed for %s", final["message_id"])

            await asyncio.gather(suggest(), remember(), *([title()] if not conv.get("title") else []))
            if self._metered(user):        # the balance after this turn and its extras
                await emit("credits", (await self.credits.balance(user["user_id"])).to_dict())
        except Exception as e:
            log.exception("turn failed in conversation %s", cid)
            obs.fail(root, e)
            if assistant:
                await self.repo.complete_message(
                    assistant["message_id"],
                    [{"type": "text", "text": "Sorry, something went wrong while answering. Please try again."}],
                    status="error", model=active_model(), stop_reason="error", usage={},
                    latency_ms=int((time.perf_counter() - t0) * 1000), metadata={},
                    error={"type": type(e).__name__, "message": str(e)[:1000]})
            await emit("error", {"message": "Something went wrong while answering. Please try again.",
                                 "type": type(e).__name__})
        finally:
            if self._steering.get(cid) is inbox:      # a later turn of this chat may already have its own inbox
                self._steering.pop(cid)
            await self.context.release(cid, lock)
            await emit("done", {"conversation_id": cid})

    async def _save_stopped(self, user: dict, cid: str, assistant: dict, streamed: str, partial: TurnResult | None,
                            emit, root, t0: float) -> None:
        """Save a turn the user stopped: what they saw, what ran (audit) and what it cost."""
        text = finish_partial(streamed, partial)
        ms = int((time.perf_counter() - t0) * 1000)
        blocks, citations = (partial.blocks, partial.citations) if partial else ([], [])
        charts, files = (partial.charts, partial.files) if partial else ([], [])
        alerts = partial.alerts if partial else []
        tool_calls, usage = (partial.tool_calls, partial.usage) if partial else ([], {})
        content = [*blocks, *([{"type": "text", "text": text}] if text else []), *charts,
                   *({"type": "file", **f} for f in files), *alerts, *({"type": "citation", **c} for c in citations)]
        agents = sorted({t["agent_name"] for t in tool_calls if t.get("agent_name") not in (None, "copilot")})
        final = await self.repo.complete_message(
            assistant["message_id"], content, status="cancelled", model=partial.model if partial else active_model(),
            stop_reason="cancelled", usage=usage, latency_ms=ms,
            metadata={"agents": agents, "llm_calls": usage.get("llm_calls", 0), "citations": len(citations),
                      "charts": len(charts), "stopped": {"by": "user", "after_ms": ms, "answer_chars": len(text)},
                      **({"files": len(files)} if files else {}),
                      **({"steering": partial.steering} if partial and partial.steering else {}),
                      **({"prompts": {p["name"]: p["version"] for p in partial.prompts}} if partial else {})})
        if tool_calls:
            await self.repo.insert_tool_calls(assistant["message_id"], tool_calls)
        if self._metered(user) and partial:        # tokens already used are charged, as for any turn
            await self.credits.charge(user["user_id"], "chat_turn", partial.model, usage.get("input_tokens", 0),
                                      usage.get("output_tokens", 0), assistant["message_id"])
            if partial.extra_cost_usd:
                await self.credits.charge_usd(user["user_id"], "image", settings().image_model,
                                              partial.extra_cost_usd, assistant["message_id"])
        await self.context.append(cid, {"id": final["message_id"], "role": "assistant", "text": stopped_text(text),
                                        **({"sources": src} if (src := message_sources(citations)) else {})},
                                  final["message_id"])
        root.set_attributes({"stopped_by_user": True, "stopped_after_ms": ms, "tool_calls": len(tool_calls)})
        root.set_outputs({"answer": text, "stop_reason": "cancelled", "agents": agents,
                          "sources": [c["id"] for c in citations], "usage": usage})
        obs.tag_trace(response_preview=text[:300], tags={"stopped": "true"})
        log.info("turn stopped by the user in %s after %d ms (%d tool calls)", cid, ms, len(tool_calls))
        await emit("turn.cancelled", {"message": final})
        if self._metered(user):
            await emit("credits", (await self.credits.balance(user["user_id"])).to_dict())

    # -- answer cache --------------------------------------------------------------------------------
    async def _probe(self, user: dict, persona: str, text: str, root) -> Probe | None:
        try:
            return await self.cache.probe(user, persona, text)
        except Exception as e:  # noqa: BLE001 - no cache this turn; answer normally
            log.warning("answer cache probe failed: %s", e)
            root.set_attributes({"answer_cache": f"unavailable: {type(e).__name__}"})
            return None

    async def _lookup(self, probe: Probe, user: dict, root) -> CacheHit | None:
        try:
            hit = await self.cache.lookup(probe, user)
        except Exception as e:  # noqa: BLE001
            log.warning("answer cache lookup failed: %s", e)
            return None
        root.set_attributes({"answer_cache": f"hit {hit.entry_id} ({hit.similarity})" if hit else "miss",
                             "answer_cache.entities": ",".join(probe.entities)})
        return hit

    async def _serve_cached(self, user: dict, conv: dict, text: str, assistant: dict, hit: CacheHit, emit,
                            lock: str, root, t0: float) -> None:
        """Answer from the cache: the source answer's text, charts and sources, without any LLM call or credits.
        The data the user sees is audited (tool call `answer_cache`), like any data access."""
        cid = conv["conversation_id"]
        citations = [b for b in hit.content if b.get("type") == "citation"]
        charts = [b for b in hit.content if b.get("type") == "chart"]
        answer = "\n\n".join(b.get("text", "") for b in hit.content if b.get("type") == "text").strip()
        for ch in charts:      # with their rows, as the live view expects
            await emit("chart", {"chart": ch, "sources": [c for c in citations if c.get("id") in (ch.get("source_ids") or [])]})
        await emit("answer.delta", {"text": answer})
        ms = int((time.perf_counter() - t0) * 1000)
        final = await self.repo.complete_message(
            assistant["message_id"], hit.content, status="complete", model=hit.model, stop_reason="cache",
            usage={"input_tokens": 0, "output_tokens": 0}, latency_ms=ms,
            metadata={"cache": cache_meta(hit), "agents": [], "llm_calls": 0, "citations": len(citations),
                      "charts": len(charts), "prompts": {p["name"]: p["version"] for p in hit.prompts},
                      **({"suggestions": hit.suggestions} if hit.suggestions else {})})
        await self.repo.insert_tool_calls(assistant["message_id"], [{
            "tool_use_id": f"cache-{hit.entry_id[:8]}", "tool_name": "answer_cache", "agent_name": "copilot",
            "input": {"entry_id": hit.entry_id, "similarity": hit.similarity},
            "output": {"source_message_id": hit.source_message_id, "cached_at": hit.cached_at,
                       "sources": [c.get("id") for c in citations]},
            "status": "success", "data_scope": [s["id"] for s in user["scope"]], "duration_ms": ms}])
        await self.context.append(cid, {"id": final["message_id"], "role": "assistant", "text": answer,
                                        **({"sources": src} if (src := message_sources(citations)) else {})},
                                  final["message_id"])
        await emit("answer.completed", {"message": final})
        await self.context.release(cid, lock)
        await self.cache.record_hit(hit.entry_id)
        root.set_outputs({"answer": answer, "stop_reason": "cache", "cache": cache_meta(hit),
                          "sources": [c.get("id") for c in citations]})
        obs.tag_trace(response_preview=answer[:300], tags={"answer_cache": "hit"})
        if not conv.get("title"):
            t = hit.title or clean_title(text) or text[:60]
            await self.repo.set_title(cid, t)
            await emit("conversation.title", {"conversation_id": cid, "title": t})
        await emit("suggestions", {"message_id": final["message_id"], "questions": hit.suggestions})

    async def _title(self, question: str, answer: str, session: dict, on_usage=None) -> str:
        try:
            prompt = await registry().aget("chat_title")
            r = await obs.acomplete(
                async_openai_client(), "Title", model=settings().llm_model, max_tokens=20, temperature=0,
                messages=[{"role": "system", "content": prompt.render(prompt_vars(session, "chat_title"))},
                          {"role": "user", "content": f"Question: {question}\nAnswer: {answer[:600]}"}])
            if on_usage and (u := getattr(r, "usage", None)):
                await on_usage(settings().llm_model, u.prompt_tokens or 0, u.completion_tokens or 0)
            return clean_title(r.choices[0].message.content or "") or question[:60]
        except Exception:  # noqa: BLE001
            return question[:60]
