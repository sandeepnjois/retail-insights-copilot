"""Live voice: talk to the chat, like a voice mode.

The voice is only the ears and the mouth. What the user says becomes an ordinary chat message (the browser sends
it through the same path as typed text), the copilot answers in the chat as usual (agents, charts, sources,
files, credits), and the answer is read aloud as it streams. Nothing is said that isn't in the chat.

    browser ──WS /api/voice/live──► API (this module) ──WS──► LLM gateway /v1/realtime (VOICE_AGENT_MODEL)
      mic PCM16 24 kHz ─────────────────────────────────────► input_audio_buffer.append (server VAD)
      ◄── {transcript: user} ───────────────────────────────── input_audio_transcription.completed
      (browser posts it as a chat turn, streams the answer)
      {speak: answer text} ──► speakable() parts ────────────► conversation.item "<read>part</read>" + response.create
      ◄── voice audio ───────────────────────────────────────── response.output_audio.delta

The realtime model starts a reply of its own after every utterance whatever the session says
(`create_response: false` is ignored), so replies this relay didn't ask for are cancelled and their audio dropped.
When the user starts speaking, queued speech is dropped and the browser flushes what it was playing (barge-in).

The gateway key stays on the server: the browser only talks to this relay, with its session cookie. The reading
instructions are the generic registry template `voice_agent`, filled from the user's session context.

Each call is a row in app.voice_sessions (model, voice, duration, cost, what was heard and said). Connected time is
charged as ledger kind `voice` (VOICE_AGENT_USD_PER_MINUTE); the answers are charged as normal chat turns.
A call ends when the user hangs up, after VOICE_AGENT_MAX_MINUTES, or when the user's credit runs out.

Browser protocol (JSON text frames)
  → {type: audio, audio: <base64 PCM16 24 kHz mono>} | {type: speak, text, final?} | {type: interrupt}
    {type: conversation, conversation_id} | {type: end}
  ← {type: ready, ...} | {type: audio, audio} | {type: speech_started} | {type: transcript, role: user, text}
    {type: spoken, text} | {type: error, message} | {type: ended, reason, seconds, cost_usd}
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections import deque
from urllib.parse import urlparse

import websockets
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from psycopg.types.json import Jsonb

from retail_insights_copilot.accounts.router import COOKIE
from retail_insights_copilot.api.voice import speakable
from retail_insights_copilot.config import settings
from retail_insights_copilot.prompts.registry import registry
from retail_insights_copilot.prompts.session import prompt_vars

log = logging.getLogger("voice.live")
router = APIRouter(prefix="/api/voice", tags=["voice"])

RATE = 24000
PART_CHARS = 500                          # speech is read in sentence-aligned parts of about this size
SPEAK_TAG = "ric-speak"
_LOCAL = re.compile(r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$")


def speech_parts(text: str, limit: int = PART_CHARS) -> list[str]:
    """Sentence-aligned parts of about `limit` characters (a long sentence stays whole)."""
    parts, cur = [], ""
    for sentence in re.split(r"(?<=[.!?])\s+", text.replace("\n", " ").strip()):
        if cur and len(cur) + len(sentence) + 1 > limit:
            parts.append(cur)
            cur = ""
        cur = f"{cur} {sentence}".strip()
    return [*parts, cur] if cur else parts


def origin_ok(origin: str | None) -> bool:
    """Browsers send cookies on cross-site WebSocket upgrades and CORS doesn't apply, so check the Origin: the app
    itself (local dev), a `make share` tunnel, or SHARE_HOSTS. Non-browser clients send no Origin."""
    if not origin or _LOCAL.match(origin):
        return True
    host = urlparse(origin).hostname or ""
    shared = [h.strip() for h in os.getenv("SHARE_HOSTS", "").split(",") if h.strip()]
    return host.endswith(".trycloudflare.com") or host in shared


async def _user(app, token: str) -> dict | None:
    session = await app.state.accounts.resolve(token or "")
    user = await app.state.repo.get_user(session["username"]) if session else None
    if user:
        user["metered"] = session["metered"]
    return user


@router.get("/live/options")
async def options(request: Request) -> dict:
    await request.app.state.current_user(request)
    s = settings()
    return {"enabled": bool(s.voice_agent_model), "model": s.voice_agent_model, "voice": s.voice_agent_voice,
            "max_minutes": s.voice_agent_max_minutes, "usd_per_minute": s.voice_agent_usd_per_minute}


class LiveCall:
    def __init__(self, ws: WebSocket, user: dict, conversation_id: str | None):
        self.ws, self.user = ws, user
        self.app = ws.app
        self.cid = conversation_id
        self.voice = settings().voice_agent_voice
        self.persona = user["default_persona"]
        self.up = None
        self.t0 = time.monotonic()
        self.transcript: list[dict] = []
        self.turns = 0
        self.session_id: str | None = None
        self.closed = False
        self.instructions = ""
        # speech: parts waiting to be read, the part asked for (response not created yet), the response reading
        self.queue: deque[str] = deque()
        self.asking: str | None = None           # text of the part requested, until its response is created
        self.asking_part: str | None = None      # its tag; None once an interruption voided it
        self.mine: str | None = None             # id of the response reading a part
        self.parts = 0
        self.read_items: list[str] = []          # our <read> items, removed once read

    # -- plumbing ---------------------------------------------------------------------------------
    async def send(self, msg: dict) -> None:
        if self.closed:
            return
        try:
            await self.ws.send_text(json.dumps(msg, default=str))
        except Exception:  # noqa: BLE001 - the browser went away; the read loop ends the call
            self.closed = True

    async def upstream(self, event: dict) -> None:
        await self.up.send(json.dumps(event))

    def seconds(self) -> int:
        return int(time.monotonic() - self.t0)

    def cost(self) -> float:
        return round(self.seconds() / 60 * settings().voice_agent_usd_per_minute, 6)

    # -- call -------------------------------------------------------------------------------------
    async def run(self) -> None:
        s = settings()
        ctx, _ = await self.app.state.sessions.get(self.user, self.persona)
        self.voice = (await self.app.state.preferences.get(self.user["user_id"])).live_voice or self.voice   # Settings
        prompt = await registry().aget("voice_agent")
        self.instructions = prompt.render(prompt_vars(ctx, "voice_agent"))
        async with self.app.state.pool.connection() as conn:
            r = await (await conn.execute("""
                INSERT INTO app.voice_sessions (user_id, conversation_id, model, voice) VALUES (%s, %s, %s, %s)
                RETURNING session_id::text""", (self.user["user_id"], self.cid, s.voice_agent_model, self.voice))).fetchone()
        self.session_id = r["session_id"]
        reason = "error"
        try:
            async with websockets.connect(f"{s.realtime_url}?model={s.voice_agent_model}", max_size=None,
                                          additional_headers={"Authorization": f"Bearer {s.llm_api_key}"},
                                          open_timeout=15, ping_interval=20) as up:
                self.up = up
                await self.upstream({"type": "session.update", "session": {
                    "type": "realtime", "instructions": self.instructions,
                    "audio": {"input": {"format": {"type": "audio/pcm", "rate": RATE},
                                        "turn_detection": {"type": "server_vad", "create_response": False,
                                                           "interrupt_response": True, "silence_duration_ms": 700}},
                              "output": {"format": {"type": "audio/pcm", "rate": RATE}, "voice": self.voice}}}})
                await self.send({"type": "ready", "session_id": self.session_id, "model": s.voice_agent_model,
                                 "voice": self.voice, "rate": RATE, "conversation_id": self.cid,
                                 "max_seconds": s.voice_agent_max_minutes * 60,
                                 "usd_per_minute": s.voice_agent_usd_per_minute, "prompt": prompt.ref})
                jobs = [asyncio.create_task(self.from_browser()), asyncio.create_task(self.from_upstream()),
                        asyncio.create_task(self.limits())]
                done, rest = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                reason = next(iter(done)).result() or "ended"
                for j in rest:
                    j.cancel()
        except Exception as e:  # noqa: BLE001 - tell the browser, then record the call
            log.exception("live voice call failed")
            await self.send({"type": "error", "message": f"The voice service is unavailable ({type(e).__name__})."})
            reason = "error"
        finally:
            await self.finish(reason)

    async def finish(self, reason: str) -> None:
        seconds, cost = self.seconds(), self.cost()
        if self.user.get("metered", True) and seconds > 0:
            try:
                await self.app.state.credits.charge_usd(self.user["user_id"], "voice", settings().voice_agent_model, cost)
            except Exception:  # noqa: BLE001
                log.exception("could not charge voice call %s", self.session_id)
        async with self.app.state.pool.connection() as conn:
            await conn.execute("""
                UPDATE app.voice_sessions SET ended_at = now(), seconds = %s, cost_usd = %s, end_reason = %s,
                       copilot_turns = %s, transcript = %s, conversation_id = %s WHERE session_id = %s""",
                (seconds, cost, reason[:40], self.turns, Jsonb(self.transcript[-400:]), self.cid, self.session_id))
        await self.send({"type": "ended", "reason": reason, "seconds": seconds, "cost_usd": cost})
        self.closed = True

    async def limits(self) -> str:
        """End the call at the time limit, or when the user's credit (minus this call so far) runs out."""
        s = settings()
        while True:
            await asyncio.sleep(15)
            if self.seconds() >= s.voice_agent_max_minutes * 60:
                await self.send({"type": "error", "message": f"Calls end after {s.voice_agent_max_minutes} minutes."})
                return "time_limit"
            if self.user.get("metered", True):
                bal = await self.app.state.credits.balance(self.user["user_id"])
                if not bal.unlimited and bal.remaining_credits * bal.usd_per_credit <= self.cost():
                    await self.send({"type": "error", "message": "You've used today's credits."})
                    return "credits"

    # -- speech -----------------------------------------------------------------------------------
    async def speak_next(self) -> None:
        """Read what is queued, one response at a time (the realtime API allows one in flight). The browser sends
        each sentence as soon as it is written, so the first goes out alone and later ones gather while it plays."""
        if self.asking or self.mine or not self.queue:
            return
        text = self.queue.popleft()
        while self.queue and len(text) + len(self.queue[0]) < PART_CHARS:
            text = f"{text} {self.queue.popleft()}"
        self.parts += 1
        self.asking, self.asking_part = text, str(self.parts)
        # the text goes in as a conversation item: the model ignores a response.create that adds nothing new
        await self.upstream({"type": "conversation.item.create", "item": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": f"<read>{self.asking}</read>"}]}})
        await self.upstream({"type": "response.create", "response": {
            "metadata": {"tag": SPEAK_TAG, "part": self.asking_part}}})

    async def silence(self) -> None:
        """Drop queued speech, stop the part being read and void the one requested (the browser flushes what it
        already has)."""
        self.queue.clear()
        self.asking_part = None
        if self.mine:
            await self.upstream({"type": "response.cancel", "response_id": self.mine})

    async def forget(self, *item_ids: str | None) -> None:
        """Keep the voice stateless: with what the user said (or its own earlier reads) in its context, the model
        starts adding words of its own to what it reads."""
        for item_id in filter(None, item_ids):
            await self.upstream({"type": "conversation.item.delete", "item_id": item_id})

    def ours(self, response: dict) -> bool:
        """A response reading the part requested now, not the model's own reply nor a part voided by barge-in."""
        meta = response.get("metadata") or {}
        return meta.get("tag") == SPEAK_TAG and self.asking_part is not None and meta.get("part") == self.asking_part

    @staticmethod
    def a_read(response: dict) -> bool:
        return (response.get("metadata") or {}).get("tag") == SPEAK_TAG

    # -- browser ----------------------------------------------------------------------------------
    async def from_browser(self) -> str:
        try:
            while True:
                msg = await self.ws.receive_json()
                kind = msg.get("type")
                if kind == "audio" and isinstance(msg.get("audio"), str):
                    await self.upstream({"type": "input_audio_buffer.append", "audio": msg["audio"]})
                elif kind == "speak":
                    text = speakable(str(msg.get("text", ""))[:8000])
                    self.queue.extend(speech_parts(text))
                    if msg.get("final"):
                        self.turns += 1
                    await self.speak_next()
                elif kind == "interrupt":
                    await self.silence()
                elif kind == "conversation" and msg.get("conversation_id"):
                    if await self.app.state.repo.get_conversation(msg["conversation_id"], self.user["user_id"]):
                        self.cid = msg["conversation_id"]
                elif kind == "end":
                    return "user_ended"
        except WebSocketDisconnect:
            return "disconnected"

    # -- realtime model ---------------------------------------------------------------------------
    async def from_upstream(self) -> str:
        async for raw in self.up:
            ev = json.loads(raw)
            t = ev.get("type", "")
            if t == "response.output_audio.delta":
                if ev.get("response_id") == self.mine:            # replies we didn't ask for are never heard
                    await self.send({"type": "audio", "audio": ev["delta"]})
            elif t == "response.created":
                resp = ev.get("response") or {}
                if self.ours(resp):
                    self.mine = resp.get("id")
                else:                     # the model's own reply to the user, or a part voided by barge-in
                    await self.upstream({"type": "response.cancel", "response_id": resp.get("id")})
                if self.a_read(resp):
                    self.asking = self.asking_part = None
            elif t == "response.output_audio_transcript.done" and ev.get("response_id") == self.mine:
                if said := re.sub(r"</?read>", "", ev.get("transcript", "")).strip():
                    self.transcript.append({"role": "assistant", "text": said, "t": self.seconds()})
            elif t == "conversation.item.added":
                item = ev.get("item") or {}
                if item.get("role") == "user" and any(c.get("type") == "input_text" for c in item.get("content") or []):
                    self.read_items.append(item.get("id"))
            elif t == "response.done":
                resp = ev.get("response") or {}
                done_items = [o.get("id") for o in resp.get("output") or []]
                if resp.get("id") == self.mine:
                    self.mine = None
                if self.a_read(resp):
                    done_items += self.read_items
                    self.read_items = []
                await self.forget(*done_items)
                await self.speak_next()
            elif t == "input_audio_buffer.speech_started":
                await self.silence()
                await self.send({"type": "speech_started"})
            elif t in ("conversation.item.input_audio_transcription.completed",
                       "conversation.item.input_audio_transcription.failed"):
                await self.forget(ev.get("item_id"))
                if text := (ev.get("transcript") or "").strip():
                    self.transcript.append({"role": "user", "text": text, "t": self.seconds()})
                    await self.send({"type": "transcript", "role": "user", "text": text})
            elif t == "error":
                err = ev.get("error") or {}
                code = str(err.get("code") or "")
                message = str(err.get("message", ""))
                if code == "response_in_flight" and self.asking:   # raced the model's own reply: retry after it
                    if self.asking_part:
                        self.queue.appendleft(self.asking)
                    self.asking = self.asking_part = None
                    await self.forget(*self.read_items)
                    self.read_items = []
                elif "cancel" in code or "cancel" in message.lower() or message.startswith("Item not found"):
                    log.debug("realtime: %s", err)                 # tidying up something that had already gone
                else:
                    log.warning("realtime error: %s", err)
                    await self.send({"type": "error", "message": str(err.get("message") or "Voice service error")[:300]})
        return "upstream_closed"


@router.websocket("/live")
async def live(ws: WebSocket, conversation_id: str | None = None) -> None:
    s = settings()
    if not origin_ok(ws.headers.get("origin")):
        await ws.close(code=1008)
        return
    user = await _user(ws.app, ws.cookies.get(COOKIE, ""))
    if not user:
        await ws.close(code=4401)
        return
    await ws.accept()

    async def refuse(message: str) -> None:
        await ws.send_json({"type": "error", "message": message})
        await ws.send_json({"type": "ended", "reason": "refused", "seconds": 0, "cost_usd": 0})
        await ws.close()

    if not s.voice_agent_model:
        return await refuse("Live voice is turned off.")
    if not user.get("default_persona"):
        return await refuse("Choose a profile first.")
    if user.get("metered", True) and (await ws.app.state.credits.balance(user["user_id"])).exhausted:
        return await refuse("You've used today's credits. They refill at midnight.")
    if conversation_id and not await ws.app.state.repo.get_conversation(conversation_id, user["user_id"]):
        return await refuse("Conversation not found.")
    call = LiveCall(ws, user, conversation_id)
    await call.run()
    try:
        await ws.close()
    except Exception:  # noqa: BLE001 - already closed
        pass
