"""Steer a running turn: a note the user sends while an answer is written reaches the turn (in this process, or
through Redis from another API worker) and is handed to the orchestrator as a change to the request.
No services needed."""

from __future__ import annotations

import asyncio

import pytest

from retail_insights_copilot.chat.service import ChatService, TurnRejected
from retail_insights_copilot.copilot.orchestrator import steer_message


class FakeRepo:
    async def get_conversation(self, cid, user_id):
        return {"conversation_id": cid} if cid != "missing" else None


class FakeContext:
    def __init__(self, running=False):
        self.is_running, self.pushed = running, []

    async def running(self, cid):
        return self.is_running

    async def push_steer(self, cid, text):
        self.pushed.append(text)

    async def take_steers(self, cid):
        out, self.pushed = self.pushed, []
        return out


def _service(ctx) -> ChatService:
    return ChatService(FakeRepo(), ctx, copilot=None, uploads=None, sessions=None)


def test_steer_turn_routes():
    async def run():
        user = {"user_id": "u"}
        ctx = FakeContext()
        svc = _service(ctx)
        inbox: list[str] = []
        svc._steering["c1"] = inbox                       # running in this process: straight into its inbox
        await svc.steer_turn(user, "c1", "  only the last week  ")
        assert inbox == ["only the last week"] and not ctx.pushed
        ctx.is_running = True                             # running on another worker: through Redis
        await svc.steer_turn(user, "c2", "per unit please")
        assert ctx.pushed == ["per unit please"]
        ctx.is_running = False
        with pytest.raises(TurnRejected) as e:            # nothing running: the browser asks it next instead
            await svc.steer_turn(user, "c3", "late note")
        assert e.value.status == 409
        with pytest.raises(TurnRejected) as e:
            await svc.steer_turn(user, "missing", "x")
        assert e.value.status == 404
        with pytest.raises(TurnRejected) as e:
            await svc.steer_turn(user, "c1", "   ")
        assert e.value.status == 422
        with pytest.raises(TurnRejected) as e:
            await svc.steer_turn(user, "c1", "x" * 2001)
        assert e.value.status == 413
    asyncio.run(run())


def test_watch_steer_moves_notes_into_the_inbox():
    async def run():
        ctx = FakeContext()
        svc = _service(ctx)
        work = asyncio.create_task(asyncio.sleep(10))
        inbox: list[str] = []
        watch = asyncio.create_task(svc._watch_steer("c1", work, inbox))
        await ctx.push_steer("c1", "focus on the top item")     # another worker received the note
        for _ in range(40):
            if inbox:
                break
            await asyncio.sleep(0.05)
        assert inbox == ["focus on the top item"]
        work.cancel()
        await asyncio.wait_for(watch, 2)                         # the watch ends with the turn
    asyncio.run(run())


def test_steer_message_is_a_change_not_a_new_question():
    text = steer_message(["only   the last week", "per unit"])
    assert '"only the last week" "per unit"' in text
    assert "not a new question" in text
