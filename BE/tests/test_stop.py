"""Stop (cancel) a turn: what a stopped answer keeps, how the next turn sees it, and how Stop reaches the running
turn (in this process, or through the Redis flag from another API worker). No services needed."""

from __future__ import annotations

import asyncio
import time

import pytest

from retail_insights_copilot.chat.context_cache import STOPPED_NOTE, window_entry
from retail_insights_copilot.chat.service import ChatService, TurnRejected
from retail_insights_copilot.copilot.orchestrator import TurnResult, finish_partial, stopped_calls


def _partial(citations: list[dict]) -> TurnResult:
    return TurnResult(answer="", blocks=[], citations=citations, tool_calls=[{"source_ids": ["D101"]}], usage={})


def test_finish_partial_keeps_only_sources_that_arrived():
    p = _partial([{"id": "D101", "title": "a"}, {"id": "S1", "title": "b"},
                  {"id": "D1", "title": "earlier, not cited", "reused": True},
                  {"id": "D2", "title": "earlier, cited", "reused": True}])
    text = finish_partial("Sales hit 95% [D101] and [D2]; traffic fell [D7] per the SOP [S1, S3].", p)
    assert "[D7]" not in text and "[S3]" not in text          # their agent never finished: no source to show
    assert [c["title"] for c in p.citations] == ["a", "b", "earlier, cited"]
    assert {c["id"] for c in p.citations} == {"D1", "D2", "S1"}  # renumbered and compacted
    assert all(c["cited"] for c in p.citations)
    assert p.tool_calls[0]["source_ids"] == ["D2"]              # audit follows the renumbering
    assert finish_partial("Up 4% [D1] ```json\n{\"mark\": \"bar\"}\n```", None) == "Up 4%"


def test_stopped_answer_in_the_context_window():
    content = [{"type": "text", "text": "Sales were 95%"}]
    assert window_entry("m", "assistant", content, "cancelled")["text"].endswith(STOPPED_NOTE)
    assert window_entry("m", "assistant", [], "cancelled")["text"] == STOPPED_NOTE
    assert window_entry("m", "assistant", content)["text"] == "Sales were 95%"


def test_stopped_calls_audit():
    rows = stopped_calls("data_analyst", "ask_data_analyst", "step-1", {"request": "q"},
                         [{"tool_name": "run_sql", "status": "success"}], time.perf_counter(), ["S101"])
    assert rows[0] == {"tool_name": "run_sql", "status": "success", "data_scope": ["S101"]}
    assert rows[1]["tool_name"] == "ask_data_analyst" and rows[1]["error_message"] == "Stopped by the user"


class FakeRepo:
    async def get_conversation(self, cid, user_id):
        return {"conversation_id": cid} if cid != "missing" else None


class FakeContext:
    def __init__(self, running=False):
        self.is_running, self.flag = running, False

    async def running(self, cid):
        return self.is_running

    async def request_stop(self, cid):
        self.flag = True

    async def take_stop(self, cid):
        hit, self.flag = self.flag, False
        return hit


def _service(ctx) -> ChatService:
    return ChatService(FakeRepo(), ctx, copilot=None, uploads=None, sessions=None)


def test_stop_turn_routes():
    async def run():
        user = {"user_id": "u"}
        ctx = FakeContext()
        svc = _service(ctx)
        work = asyncio.create_task(asyncio.sleep(10))
        svc._answering["c1"] = work                               # running in this process: cancelled directly
        await svc.stop_turn(user, "c1")
        await asyncio.sleep(0)
        assert work.cancelled() and not ctx.flag
        ctx.is_running = True                                     # running on another worker: Redis flag
        await svc.stop_turn(user, "c2")
        assert ctx.flag
        ctx.is_running, ctx.flag = False, False
        with pytest.raises(TurnRejected) as e:                    # nothing to stop
            await svc.stop_turn(user, "c3")
        assert e.value.status == 409
        with pytest.raises(TurnRejected) as e:
            await svc.stop_turn(user, "missing")
        assert e.value.status == 404
    asyncio.run(run())


def test_watch_stop_cancels_on_flag():
    async def run():
        ctx = FakeContext()
        svc = _service(ctx)
        work = asyncio.create_task(asyncio.sleep(10))
        watch = asyncio.create_task(svc._watch_stop("c1", work))
        await asyncio.sleep(0.05)
        assert not work.done()
        await ctx.request_stop("c1")                              # another worker received Stop
        await asyncio.wait_for(watch, 2)
        await asyncio.sleep(0)
        assert work.cancelled()
    asyncio.run(run())
