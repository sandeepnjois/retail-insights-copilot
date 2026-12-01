"""Agent observability: one trace per chat turn, across every service the turn touches.

    chat_turn                          [API]  root span: question in, answer + sources out
    ├─ Copilot · LLM                          every orchestrator LLM call (messages, tool calls, tokens)
    ├─ ask_data_analyst                       delegation (W3C `traceparent` in the A2A message metadata)
    │   └─ Data Analyst                [A2A agent process]
    │       ├─ Data Analyst · LLM
    │       ├─ run_sql                        tool call as the agent saw it (summarised result)
    │       │   └─ mcp.run_sql         [MCP server process] (`traceparent` in the MCP request `_meta`):
    │       │                                 resolved store scope, full result, SQL
    │       └─ ...
    ├─ ask_viz_designer -> Visualization Designer -> LLM, submit_chart (spec validation)
    └─ Copilot · LLM                          the final answer

This module is the core's tracing API. The backend is an adapter behind ports/tracing.py, chosen by `tracing:` in
config/infrastructure.yaml (MLflow today; `none` turns tracing off). With tracing off or the backend unreachable,
every helper here is a no-op and the app behaves exactly the same.

LLM and tool spans are created explicitly (not by framework autolog), so each agent's spans form one flat,
chronological list and spans from other services attach to the tool call that made them.

The trace id is saved on the assistant message (`metadata.trace_id`): the admin screen goes from any answer to its
trace, and 👍/👎 feedback is attached to the trace for evaluation. Eval runs send their turns' traces to their own
destination (`experiment_id` on the root span; validated by eval_experiment), which travels with the trace context.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any

from retail_insights_copilot.infrastructure import infra
from retail_insights_copilot.ports.tracing import NO_SPAN, Span, Tracer

__all__ = ["NO_SPAN", "Span", "ainvoke_llm", "annotate", "continue_trace", "enabled", "eval_experiment",
           "experiment_url", "fail", "get_trace", "init_tracing", "link_prompts", "llm_span", "log_user_feedback",
           "propagation_headers", "record_usage", "session_url", "span", "tag_trace", "trace_url"]


def _tracer() -> Tracer:
    return infra().tracer


def enabled() -> bool:
    return _tracer().enabled


def init_tracing(service: str) -> bool:
    """Name this process and start its tracer (once, at startup). Returns whether tracing is on."""
    infra().start(service)
    return enabled()


# -- spans ----------------------------------------------------------------------------------------------------------
def span(name: str, span_type: str = "UNKNOWN", inputs: Any = None, attributes: dict | None = None,
         experiment_id: str | None = None):
    """Context manager: a child of the active span (or a new trace). `experiment_id` sends a new trace (root span
    only), and every span other services add to it, to that destination instead of the default."""
    return _tracer().span(name, span_type, inputs, attributes, experiment_id)


def continue_trace(carrier: dict | None, name: str, span_type: str = "UNKNOWN", inputs: Any = None,
                   attributes: dict | None = None):
    """Context manager: continue a trace started in another service (`carrier` holds its `traceparent`). Without a
    carrier (a call that didn't come from a traced turn) it is a no-op, so health checks create no orphan traces."""
    return _tracer().continue_trace(carrier, name, span_type, inputs, attributes)


def propagation_headers() -> dict[str, str]:
    """The active trace context, to send to another service ({} when not tracing)."""
    return _tracer().propagation_headers()


def record_usage(sp: Span, input_tokens: int, output_tokens: int) -> None:
    if sp is not NO_SPAN:
        _tracer().record_usage(sp, input_tokens, output_tokens)


def fail(sp: Span, error: BaseException) -> None:
    """Mark a span failed when the error is handled (so it never propagates through the span)."""
    if sp is NO_SPAN:
        return
    sp.record_exception(error)
    sp.set_status("ERROR")


def annotate(attributes: dict) -> None:
    """Add attributes to the active span, e.g. the store scope an MCP call was resolved to."""
    _tracer().annotate(attributes)


def tag_trace(*, tags: dict | None = None, session_id: str | None = None, user: str | None = None,
              request_preview: str | None = None, response_preview: str | None = None) -> None:
    """Searchable trace-level fields (sessions = our conversations, users = our usernames)."""
    _tracer().tag_trace(tags=tags, session_id=session_id, user=user, request_preview=request_preview,
                        response_preview=response_preview)


def link_prompts(refs: list[dict], *, trace: bool = False) -> None:
    """Record which prompt versions ({name, version, source}) shaped this span; with trace=True (only in the process
    that owns the root span: the API) the whole trace too."""
    _tracer().link_prompts(refs, trace=trace)


def eval_experiment(experiment_id: str | None) -> str | None:
    """`experiment_id` if it is an eval run's destination, else None (a request header can't send traces anywhere
    else). Blocking; call it in a thread."""
    return _tracer().eval_experiment(experiment_id)


# -- LLM calls --------------------------------------------------------------------------------------------------------
def _chat_message(m) -> dict:
    """A LangChain message as an OpenAI-style chat message (what trace UIs render as a chat)."""
    role = {"system": "system", "human": "user", "ai": "assistant", "tool": "tool"}.get(getattr(m, "type", ""), "user")
    content = m.content if isinstance(m.content, str) else "".join(
        b.get("text", "") if isinstance(b, dict) else str(b) for b in m.content or [])
    out: dict = {"role": role, "content": content}
    if role == "assistant" and getattr(m, "tool_calls", None):
        out["tool_calls"] = [{"id": tc.get("id"), "type": "function",
                              "function": {"name": tc["name"], "arguments": json.dumps(tc.get("args", {}), default=str)}}
                             for tc in m.tool_calls]
    if role == "tool":
        out["tool_call_id"] = getattr(m, "tool_call_id", None)
    return out


def _model_id(model) -> str:
    """The model name of a LangChain chat model (also through bind_tools), else the configured default."""
    for obj in (model, getattr(model, "bound", None)):
        for attr in ("model_name", "model", "model_id"):
            if isinstance(v := getattr(obj, attr, None), str) and v:
                return v
    return infra().llm.chat_model_id


class _LlmHandle:
    def __init__(self, sp: Span):
        self.span = sp

    def record(self, response) -> None:
        if self.span is NO_SPAN:
            return
        self.span.set_outputs(_chat_message(response))
        if u := getattr(response, "usage_metadata", None):
            record_usage(self.span, u.get("input_tokens", 0), u.get("output_tokens", 0))


@contextmanager
def llm_span(agent: str, messages: list, tools: list | None = None, model=None):
    """Span for one LLM call by `agent`; call `.record(response)` on the yielded handle."""
    if not enabled():
        yield _LlmHandle(NO_SPAN)
        return
    attrs = {"gen_ai.request.model": _model_id(model), "agent": agent}
    if tools:
        attrs["llm.tools"] = [getattr(x, "name", str(x)) for x in tools]
    with span(f"{agent} · LLM", "CHAT_MODEL", inputs={"messages": [_chat_message(m) for m in messages]},
              attributes=attrs) as sp:
        yield _LlmHandle(sp)


async def ainvoke_llm(model, messages: list, agent: str, tools: list | None = None):
    """`model.ainvoke(messages)` as a CHAT_MODEL span (inputs, output, tool calls, token usage)."""
    from retail_insights_copilot.llm import repair_tool_names

    names = {getattr(t, "name", None) or (t.get("name") if isinstance(t, dict) else None) for t in tools or []}
    with llm_span(agent, messages, tools, model) as h:
        out = repair_tool_names(await model.ainvoke(messages), names - {None})
        h.record(out)
        return out


# -- reading traces and feedback (admin screen) -------------------------------------------------------------------
def get_trace(trace_id: str) -> dict | None:
    """A trace as plain JSON for the UI: trace info + flat span list (parent ids give the tree). Blocking."""
    t = _tracer().get_trace(trace_id)
    if t is not None:
        t["mlflow_url"] = trace_url(trace_id)          # field name kept for the UI
    return t


def experiment_url() -> str | None:
    """All traces of this app in the tracing UI."""
    return _tracer().experiment_url()


def trace_url(trace_id: str) -> str | None:
    return _tracer().trace_url(trace_id)


def session_url(conversation_id: str) -> str | None:
    """A whole conversation in the tracing UI."""
    return _tracer().session_url(conversation_id)


def log_user_feedback(trace_id: str, rating: int, username: str, reasons: list[str] | None = None,
                      comment: str | None = None) -> None:
    """Attach a user's 👍/👎 to the trace. Blocking; call it in a thread."""
    _tracer().log_feedback(trace_id, rating, username, reasons, comment)
