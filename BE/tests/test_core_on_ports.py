"""Core behaviour on top of the ports, with in-memory / fake adapters: no services needed.

These double as examples of running the core in another host (or a test) by swapping adapters.
"""

from __future__ import annotations

import textwrap

import pytest

from retail_insights_copilot import llm, observability as obs
from retail_insights_copilot.adapters.memory_cache import MemoryCache
from retail_insights_copilot.adapters.mlflow_tracing import MlflowTracer
from retail_insights_copilot.adapters.noop import BundledPromptStore
from retail_insights_copilot.chat.context_cache import ConversationContext
from retail_insights_copilot.infrastructure import Infrastructure, infra, load_config, set_infra
from retail_insights_copilot.ports.llm import Completion, LLMProvider, Usage
from retail_insights_copilot.ports.prompts import PromptStore, StoredPrompt
from retail_insights_copilot.ports.tracing import NO_SPAN
from retail_insights_copilot.prompts.registry import PromptRegistry
from retail_insights_copilot.prompts.session import SessionContextStore


class FakeLLM(LLMProvider):
    def __init__(self):
        self.calls: list[dict] = []

    @property
    def chat_model_id(self) -> str:
        return "fake/chat"

    @property
    def fast_model_id(self) -> str:
        return "fake/fast"

    def chat_model(self, *, model=None, streaming=False, temperature=0):
        raise NotImplementedError

    async def complete(self, messages, *, model=None, max_tokens=None, temperature=0, json_mode=False):
        self.calls.append({"messages": messages, "model": model, "json_mode": json_mode})
        return Completion(text="A short title", model=model or self.chat_model_id, usage=Usage(12, 3))


@pytest.fixture
def local_infra(tmp_path):
    """A process infrastructure of in-memory adapters (tracing off, bundled prompts, fake LLM)."""
    p = tmp_path / "infrastructure.yaml"
    p.write_text(textwrap.dedent("""
        cache: {adapter: memory}
        tracing: {adapter: none}
        prompt_store: {adapter: bundled}
    """))
    previous = infra()
    inf = Infrastructure(load_config(p))
    inf.override("llm", FakeLLM())
    set_infra(inf)
    yield inf
    set_infra(previous)


# -- llm ------------------------------------------------------------------------------------------------------------
async def test_complete_goes_through_the_configured_llm(local_infra):
    c = await llm.complete("Title", [{"role": "user", "content": "q"}], max_tokens=20)
    assert (c.text, c.model, c.usage.total_tokens) == ("A short title", "fake/chat", 15)
    assert local_infra.llm.calls[0]["model"] == "fake/chat"
    assert llm.fast_model_id() == "fake/fast"


# -- tracing --------------------------------------------------------------------------------------------------------
def test_tracing_off_yields_no_spans(local_infra):
    assert not obs.enabled()
    with obs.span("x") as sp:
        assert sp is NO_SPAN
    with obs.continue_trace({"traceparent": "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"}, "y") as sp:
        assert sp is NO_SPAN
    assert obs.propagation_headers() == {}
    obs.fail(NO_SPAN, RuntimeError("ignored"))
    assert obs.get_trace("tr-1") is None


def test_an_unstarted_mlflow_tracer_is_a_no_op():
    t = MlflowTracer(tracking_uri="")
    assert not t.start("test")
    with t.continue_trace(None, "x") as sp:
        assert sp is NO_SPAN
    assert t.propagation_headers() == {} and t.trace_url("t") is None


# -- prompts --------------------------------------------------------------------------------------------------------
class OneVersionStore(PromptStore):
    source = "fake"

    def get(self, full_name, alias):
        return StoredPrompt(template="Hello {{user_display_name}}", version="7") if full_name == "ns.chat_title" else None


class BrokenStore(PromptStore):
    def get(self, full_name, alias):
        raise RuntimeError("store down")


def test_prompts_come_from_the_store_and_fall_back_to_bundled_templates():
    reg = PromptRegistry(store=OneVersionStore(), namespace="ns")
    p = reg.get("chat_title")
    assert (p.source, p.version, p.full_name) == ("fake", "7", "ns.chat_title")
    assert p.render({"user_display_name": "Dana"}) == "Hello Dana"
    assert reg.get("follow_ups").source == "bundled"                     # not in the store
    assert PromptRegistry(store=BrokenStore()).get("chat_title").source == "bundled"
    assert PromptRegistry(store=BundledPromptStore()).get("chat_title").version == "bundled"


# -- conversation window + turn lock on the cache port -----------------------------------------------------------
async def test_turn_lock_is_single_flight_and_released_only_by_its_holder():
    ctx = ConversationContext(MemoryCache(), pool=None)
    token = await ctx.acquire("c1")
    assert token and await ctx.acquire("c1") is None
    await ctx.release("c1", "not-the-holder")
    assert await ctx.acquire("c1") is None
    await ctx.release("c1", token)
    assert await ctx.acquire("c1")


async def test_window_appends_keep_the_last_n_and_move_the_leaf():
    ctx = ConversationContext(MemoryCache(), pool=None)
    ctx.n = 3
    await ctx._write("c1", {"leaf": "m0", "persona": "store_manager", "messages": []})
    for i in range(1, 6):
        await ctx.append("c1", {"id": f"m{i}", "role": "user", "text": f"q{i}"}, f"m{i}")
    w = await ctx.load("c1", "m5")                                       # cache hit: no database needed
    assert (w.source, w.persona, [m["id"] for m in w.messages]) == ("cache", "store_manager", ["m3", "m4", "m5"])
    info = await ctx.inspect("c1")
    assert info["cached"] and info["meta"]["leaf"] == "m5" and info["ttl_seconds"] > 0
    await ctx.append("c2", {"id": "x", "role": "user", "text": "q"}, "x")   # nothing cached: no-op
    assert not (await ctx.inspect("c2"))["cached"]


async def test_session_context_reads_slide_and_sign_out_clears_every_persona():
    cache = MemoryCache()
    store = SessionContextStore(cache, pool=None, profile=object())
    await cache.set(store.key("u1", "store_manager"), '{"vars": {"a": "1"}}', ttl=5)
    await cache.set(store.key("u1", "district_manager"), "{}", ttl=5)
    await cache.set(store.key("u2", "store_manager"), "{}", ttl=5)
    ctx, source = await store.get({"user_id": "u1"}, "store_manager")
    assert (ctx["vars"], source) == ({"a": "1"}, "cache")
    assert await cache.ttl(store.key("u1", "store_manager")) > 5          # sliding TTL refreshed
    assert await store.clear("u1") == 2
    assert await cache.get(store.key("u2", "store_manager")) == "{}"

