"""Agent observability: one MLflow trace per chat turn, across every service the turn touches.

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

LLM and tool spans are created explicitly (not by LangChain autolog): autolog's inline tracer lets
each LangGraph step nest under the previous one, and without it our cross-service spans can't attach
to the tool call that made them. Explicit spans give one flat, chronological list per agent.

Each process sends its own spans to the same MLflow server, which joins them into one trace by
trace id. The trace id is saved on the assistant message (`metadata.trace_id`), so the admin
screen can go from any answer to its trace, and 👍/👎 feedback is attached to the trace as an
assessment for evaluation.

Eval runs send their turns' traces to their own experiment: the API starts the root span with
`experiment_id` (only for experiments tagged eval_type=regression, see `eval_experiment`), and the id
travels with the trace context (`mlflow_experiment_id` next to `traceparent`) so the A2A agents and MCP
servers export their spans to the same experiment. Everything else goes to MLFLOW_EXPERIMENT.

Tracing is optional. If MLFLOW_TRACKING_URI is unset or the server is unreachable at startup,
every helper here is a no-op and the app behaves exactly as before.
"""

from __future__ import annotations

import logging
import threading
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

from retail_insights_copilot.config import settings

log = logging.getLogger("observability")

_enabled = False
_experiment_id: str | None = None
_service = ""
_trace_experiment: ContextVar[str | None] = ContextVar("trace_experiment", default=None)   # non-default destination
EXPERIMENT_KEY = "mlflow_experiment_id"     # carrier key next to `traceparent`


class _NoSpan:
    """Stand-in for an MLflow span when tracing is off."""
    trace_id = None
    span_id = None

    def __getattr__(self, _name):           # set_inputs, set_outputs, set_attributes, set_status, ...
        return lambda *a, **k: None


NO_SPAN = _NoSpan()


def enabled() -> bool:
    return _enabled


def experiment_id() -> str | None:
    return _experiment_id


def init_tracing(service: str) -> bool:
    """Call once per process at startup. Returns whether tracing is on."""
    global _enabled, _experiment_id, _service
    import mlflow

    _service = service
    s = settings()
    if not s.mlflow_tracking_uri:
        mlflow.tracing.disable()
        log.info("[%s] tracing off (MLFLOW_TRACKING_URI is not set)", service)
        return False
    try:   # fail fast: the MLflow client retries for minutes against a server that is down
        urllib.request.urlopen(f"{s.mlflow_tracking_uri.rstrip('/')}/health", timeout=2)
    except Exception as e:  # noqa: BLE001
        mlflow.tracing.disable()
        log.warning("[%s] tracing off: MLflow not reachable at %s (%s)", service, s.mlflow_tracking_uri, e)
        return False
    try:
        mlflow.set_tracking_uri(s.mlflow_tracking_uri)
        try:
            exp = mlflow.set_experiment(s.mlflow_experiment)
        except Exception:  # noqa: BLE001 - another service created it at the same moment
            exp = mlflow.set_experiment(s.mlflow_experiment)
    except Exception as e:  # noqa: BLE001
        mlflow.tracing.disable()
        log.warning("[%s] tracing off: %s", service, e)
        return False
    _enabled, _experiment_id = True, exp.experiment_id
    log.info("[%s] tracing to MLflow %s (experiment %s)", service, s.mlflow_tracking_uri, s.mlflow_experiment)
    return True


# -- spans --------------------------------------------------------------------------------------
@contextmanager
def span(name: str, span_type: str = "UNKNOWN", inputs: Any = None, attributes: dict | None = None,
         experiment_id: str | None = None):
    """A child of the active span (or a new trace if there is none). `experiment_id` sends a new trace (root
    span only) and every span other services add to it to that experiment instead of MLFLOW_EXPERIMENT."""
    if not _enabled:
        yield NO_SPAN
        return
    import mlflow

    kwargs = {}
    if experiment_id:
        from mlflow.entities.trace_location import MlflowExperimentLocation
        kwargs["trace_destination"] = MlflowExperimentLocation(experiment_id)
    token = _trace_experiment.set(experiment_id) if experiment_id else None
    try:
        with mlflow.start_span(name, span_type=span_type, attributes={"service": _service, **(attributes or {})},
                               **kwargs) as sp:
            if inputs is not None:
                sp.set_inputs(inputs)
            yield sp
    finally:
        if token is not None:
            _trace_experiment.reset(token)


@lru_cache(maxsize=256)
def eval_experiment(experiment_id: str | None) -> str | None:
    """`experiment_id` if it names an eval experiment (tag eval_type=regression), else None - so a request
    header can't send traces anywhere else. Blocking (HTTP to MLflow); call it in a thread."""
    if not _enabled or not experiment_id or not str(experiment_id).isdigit():
        return None
    from mlflow import MlflowClient

    try:
        exp = MlflowClient().get_experiment(str(experiment_id))
    except Exception:  # noqa: BLE001
        return None
    return exp.experiment_id if exp.lifecycle_stage == "active" and exp.tags.get("eval_type") == "regression" else None


def _chat_message(m) -> dict:
    """A LangChain message as an OpenAI-style chat message (MLflow renders these as a chat)."""
    role = {"system": "system", "human": "user", "ai": "assistant", "tool": "tool"}.get(getattr(m, "type", ""), "user")
    content = m.content if isinstance(m.content, str) else "".join(
        b.get("text", "") if isinstance(b, dict) else str(b) for b in m.content or [])
    out: dict = {"role": role, "content": content}
    if role == "assistant" and getattr(m, "tool_calls", None):
        import json
        out["tool_calls"] = [{"id": tc.get("id"), "type": "function",
                              "function": {"name": tc["name"], "arguments": json.dumps(tc.get("args", {}), default=str)}}
                             for tc in m.tool_calls]
    if role == "tool":
        out["tool_call_id"] = getattr(m, "tool_call_id", None)
    return out


def _record_llm(sp, out) -> None:
    sp.set_outputs(_chat_message(out))
    if u := getattr(out, "usage_metadata", None):
        from mlflow.tracing.constant import SpanAttributeKey
        sp.set_attribute(SpanAttributeKey.CHAT_USAGE, {"input_tokens": u.get("input_tokens", 0),
                                                       "output_tokens": u.get("output_tokens", 0),
                                                       "total_tokens": u.get("total_tokens", 0)})


@contextmanager
def llm_span(agent: str, messages: list, tools: list | None = None):
    """Span for one LLM call by `agent`; call `.record(response)` on the yielded handle."""
    if not _enabled:
        yield _LlmHandle(NO_SPAN)
        return
    from mlflow.tracing.constant import SpanAttributeKey

    from retail_insights_copilot.llm import active_model
    attrs = {SpanAttributeKey.MODEL: active_model(), "agent": agent}
    if tools:
        attrs["llm.tools"] = [getattr(x, "name", str(x)) for x in tools]
    with span(f"{agent} · LLM", "CHAT_MODEL", inputs={"messages": [_chat_message(m) for m in messages]},
              attributes=attrs) as sp:
        yield _LlmHandle(sp)


class _LlmHandle:
    def __init__(self, sp):
        self.span = sp

    def record(self, response) -> None:
        if self.span is not NO_SPAN:
            _record_llm(self.span, response)


async def ainvoke_llm(model, messages: list, agent: str, tools: list | None = None):
    """`model.ainvoke(messages)` as a CHAT_MODEL span (inputs, output, tool calls, token usage)."""
    from retail_insights_copilot.llm import repair_tool_names

    names = {getattr(t, "name", None) or (t.get("name") if isinstance(t, dict) else None) for t in tools or []}
    with llm_span(agent, messages, tools) as h:
        out = repair_tool_names(await model.ainvoke(messages), names - {None})
        h.record(out)
        return out


async def acomplete(client, agent: str, **kwargs):
    """`client.chat.completions.create(**kwargs)` (OpenAI SDK) as a CHAT_MODEL span with the model actually used
    and its token usage - so side calls (titles, suggestions) count in the turn's tokens and cost too."""
    if not _enabled:
        return await client.chat.completions.create(**kwargs)
    from mlflow.tracing.constant import SpanAttributeKey

    with span(f"{agent} · LLM", "CHAT_MODEL", inputs={"messages": kwargs.get("messages", [])},
              attributes={SpanAttributeKey.MODEL: kwargs.get("model"), "agent": agent}) as sp:
        r = await client.chat.completions.create(**kwargs)
        sp.set_outputs({"role": "assistant", "content": r.choices[0].message.content if r.choices else None})
        if u := getattr(r, "usage", None):
            sp.set_attribute(SpanAttributeKey.CHAT_USAGE, {"input_tokens": u.prompt_tokens or 0,
                                                           "output_tokens": u.completion_tokens or 0,
                                                           "total_tokens": u.total_tokens or 0})
        return r


def fail(sp, error: BaseException) -> None:
    """Mark a span failed when the error is handled (so it never propagates through the span)."""
    if sp is NO_SPAN:
        return
    sp.record_exception(error)
    sp.set_status("ERROR")


def annotate(attributes: dict) -> None:
    """Add attributes to the active span, e.g. the store scope an MCP call was resolved to."""
    if not _enabled:
        return
    import mlflow

    if (sp := mlflow.get_current_active_span()) is not None:
        sp.set_attributes(attributes)


def tag_trace(*, tags: dict | None = None, session_id: str | None = None, user: str | None = None,
              request_preview: str | None = None, response_preview: str | None = None) -> None:
    """Searchable trace-level fields (MLflow sessions = our conversations, users = our usernames)."""
    if not _enabled:
        return
    import mlflow

    try:
        mlflow.update_current_trace(tags={k: str(v) for k, v in (tags or {}).items() if v is not None},
                                    session_id=session_id, user=user, request_preview=request_preview,
                                    response_preview=response_preview)
    except Exception as e:  # noqa: BLE001 - never fail a turn over trace metadata
        log.debug("update_current_trace failed: %s", e)


def link_prompts(refs: list[dict], *, trace: bool = False) -> None:
    """Record which registry prompt versions shaped this span (and, with trace=True, the whole trace).

    `refs` are Prompt.ref dicts ({name, version, source}). Only registry versions are linked; bundled
    fallbacks are visible in the span attribute `prompts`. trace=True only in the process that owns the root
    span (the API): it puts the prompts on the trace, so the MLflow prompt page lists the traces that used
    each version and a trace shows its prompts."""
    if not _enabled or not refs:
        return
    import mlflow

    try:
        from mlflow.entities.model_registry import PromptVersion
        from mlflow.tracing.constant import SpanAttributeKey
        from mlflow.tracing.trace_manager import InMemoryTraceManager
        from mlflow.tracing.utils.prompt import update_linked_prompts_tag

        versions = [PromptVersion(name=r["name"], version=int(r["version"]), template="")
                    for r in refs if r.get("source") == "mlflow" and str(r.get("version", "")).isdigit()]
        if (sp := mlflow.get_current_active_span()) is not None:
            sp.set_attribute("prompts", [f"{r['name']}@{r['version']}" for r in refs])
            if versions:
                sp.set_attribute(SpanAttributeKey.LINKED_PROMPTS, update_linked_prompts_tag(
                    sp.attributes.get(SpanAttributeKey.LINKED_PROMPTS), versions))
        if trace and versions and (trace_id := mlflow.get_active_trace_id()):
            for v in versions:
                InMemoryTraceManager.get_instance().register_prompt(trace_id, v)
    except Exception as e:  # noqa: BLE001 - never fail a turn over trace metadata
        log.debug("link_prompts failed: %s", e)


# -- propagation across services -----------------------------------------------------------------
def propagation_headers() -> dict[str, str]:
    """W3C trace context of the active span, to send to another service ({} when not tracing)."""
    if not _enabled:
        return {}
    import mlflow
    from mlflow.tracing import get_tracing_context_headers_for_http_request

    if mlflow.get_current_active_span() is None:
        return {}
    headers = get_tracing_context_headers_for_http_request()
    if exp := _trace_experiment.get():
        headers[EXPERIMENT_KEY] = exp
    return headers


# MLflow's own set_tracing_context_from_http_request_headers registers a placeholder for the remote
# trace and removes it when its block exits. Two problems with that for an async server:
#   1. Spans are exported by a background batch processor; if the placeholder is gone by then, the
#      spans can't be matched to their trace and are silently dropped. -> flush before leaving.
#   2. Parallel requests in the same trace (the Data Analyst calling several MCP tools at once) share
#      one placeholder; the first to finish removes it for the others. -> reference-count it.
_remote_refs: dict[int, int] = {}
_remote_lock = threading.Lock()


def _acquire_remote(otel_trace_id: int, experiment_id: str | None = None) -> bool:
    from mlflow.entities.trace_info import TraceInfo, TraceState
    from mlflow.entities.trace_location import TraceLocation
    from mlflow.tracing.trace_manager import InMemoryTraceManager
    from mlflow.tracing.utils import generate_mlflow_trace_id_from_otel_trace_id

    manager = InMemoryTraceManager.get_instance()
    with _remote_lock:
        n = _remote_refs.get(otel_trace_id, 0)
        if n == 0:
            trace_id = generate_mlflow_trace_id_from_otel_trace_id(otel_trace_id)
            with manager.get_trace(trace_id) as existing:
                if existing is not None and not existing.is_remote_trace:
                    return False          # the trace started in this very process: nothing to manage
            # the experiment the exporter sends these spans to (None = this process's MLFLOW_EXPERIMENT)
            location = TraceLocation.from_experiment_id(experiment_id) if experiment_id else None
            manager.register_trace(otel_trace_id, TraceInfo(trace_id=trace_id, trace_location=location,
                                                            request_time=None, state=TraceState.IN_PROGRESS),
                                   is_remote_trace=True)
        _remote_refs[otel_trace_id] = n + 1
        return True


def _release_remote(otel_trace_id: int) -> None:
    from mlflow.tracing.trace_manager import InMemoryTraceManager

    with _remote_lock:
        n = _remote_refs.get(otel_trace_id, 0) - 1
        if n > 0:
            _remote_refs[otel_trace_id] = n
            return
        _remote_refs.pop(otel_trace_id, None)
        InMemoryTraceManager.get_instance().pop_trace(otel_trace_id)


@contextmanager
def continue_trace(carrier: dict | None, name: str, span_type: str = "UNKNOWN", inputs: Any = None,
                   attributes: dict | None = None):
    """Continue a trace started in another service. `carrier` holds the `traceparent`.

    Without a carrier (a call that didn't come from a traced chat turn) this is a no-op, so
    health checks and ad-hoc calls don't create orphan traces."""
    traceparent = (carrier or {}).get("traceparent")
    if not _enabled or not traceparent:
        yield NO_SPAN
        return
    from mlflow.tracing.provider import get_context_api, get_current_otel_span, provider
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    token = get_context_api().attach(TraceContextTextMapPropagator().extract({"traceparent": traceparent}))
    otel_trace_id = get_current_otel_span().get_span_context().trace_id
    experiment = str((carrier or {}).get(EXPERIMENT_KEY) or "") or None
    managed = _acquire_remote(otel_trace_id, experiment)
    exp_token = _trace_experiment.set(experiment) if experiment else None   # pass it on (agent -> MCP)
    try:
        with span(name, span_type, inputs, attributes) as sp:
            yield sp
    finally:
        if exp_token is not None:
            _trace_experiment.reset(exp_token)
        try:
            provider.get().force_flush()   # hand ended spans to the exporter while the trace is registered
        except Exception as e:  # noqa: BLE001
            log.debug("span flush failed: %s", e)
        if managed:
            _release_remote(otel_trace_id)
        get_context_api().detach(token)


# -- reading traces and feedback (admin screen) -------------------------------------------------
_INTERNAL_ATTRS = ("mlflow.", "service")


def _jsonable(v: Any) -> Any:
    import json

    try:
        json.dumps(v)
        return v
    except TypeError:
        return json.loads(json.dumps(v, default=str))


def get_trace(trace_id: str) -> dict | None:
    """A trace as plain JSON for the UI: trace info + flat span list (parent ids give the tree).
    Blocking (HTTP to MLflow); call it in a thread."""
    if not _enabled:
        return None
    import mlflow

    t = mlflow.get_trace(trace_id, silent=True)
    if t is None:
        return None
    spans = sorted(t.data.spans, key=lambda s: s.start_time_ns)
    t0 = spans[0].start_time_ns if spans else 0
    out_spans = []
    for s in spans:
        attrs = s.attributes or {}
        usage = attrs.get("mlflow.chat.tokenUsage")
        out_spans.append({
            "span_id": s.span_id, "parent_id": s.parent_id, "name": s.name, "type": s.span_type or "UNKNOWN",
            "service": attrs.get("service"), "model": attrs.get("mlflow.llm.model"),
            "start_ms": round((s.start_time_ns - t0) / 1e6, 1),
            "duration_ms": round(((s.end_time_ns or s.start_time_ns) - s.start_time_ns) / 1e6, 1),
            "status": getattr(s.status.status_code, "value", str(s.status.status_code)),
            "status_message": s.status.description or None,
            "inputs": _jsonable(s.inputs), "outputs": _jsonable(s.outputs),
            "token_usage": usage,
            "attributes": _jsonable({k: v for k, v in attrs.items() if not k.startswith(_INTERNAL_ATTRS)}),
            "events": [{"name": e.name, "attributes": _jsonable(e.attributes)} for e in (s.events or [])],
        })
    info = t.info
    # MLflow's trace-level usage only counts the root process; sum every service's LLM spans instead
    usage_total = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "llm_calls": 0}
    for s in out_spans:
        if isinstance(s["token_usage"], dict):
            usage_total["llm_calls"] += 1
            for k in ("input_tokens", "output_tokens", "total_tokens"):
                usage_total[k] += int(s["token_usage"].get(k) or 0)
    return {
        "trace_id": info.trace_id, "state": getattr(info.state, "value", str(info.state)),
        "request_time": info.request_time, "duration_ms": info.execution_duration,
        "tags": {k: v for k, v in (info.tags or {}).items() if not k.startswith("mlflow.")},
        "token_usage": usage_total,
        "services": sorted({s["service"] for s in out_spans if s["service"]}),
        "assessments": [{"name": a.name, "value": _jsonable(getattr(a, "value", None)),
                         "source": getattr(a.source, "source_id", None), "rationale": a.rationale}
                        for a in (info.assessments or []) if getattr(a, "valid", True)],
        "spans": out_spans,
        "mlflow_url": trace_url(info.trace_id),
    }


def _ui(path: str) -> str | None:
    s = settings()
    base = (s.mlflow_ui_url or s.mlflow_tracking_uri).rstrip("/")
    if not base or not _experiment_id:
        return None
    return f"{base}/#/experiments/{_experiment_id}/{path}"


def experiment_url() -> str | None:
    """All traces of this app in the MLflow UI."""
    return _ui("traces")


def trace_url(trace_id: str) -> str | None:
    """The trace in the MLflow UI."""
    return _ui(f"traces/{trace_id}")


def session_url(conversation_id: str) -> str | None:
    """A whole conversation in the MLflow UI (MLflow chat sessions = our conversations)."""
    return _ui(f"chat-sessions/{conversation_id}")


def prompt_url(name: str | None = None) -> str | None:
    """The prompt registry (or one prompt) in the MLflow UI, where prompts are edited and versioned."""
    s = settings()
    base = (s.mlflow_ui_url or s.mlflow_tracking_uri).rstrip("/")
    if not base:
        return None
    return f"{base}/#/prompts/{name}" if name else f"{base}/#/prompts"


def log_user_feedback(trace_id: str, rating: int, username: str, reasons: list[str] | None = None,
                      comment: str | None = None) -> None:
    """Attach a user's 👍/👎 to the trace (one assessment per user; a changed vote updates it).
    Blocking; call it in a thread."""
    if not _enabled or not trace_id:
        return
    import mlflow
    from mlflow.entities import AssessmentSource, AssessmentSourceType

    source = AssessmentSource(source_type=AssessmentSourceType.HUMAN, source_id=username)
    try:
        existing = None
        if (t := mlflow.get_trace(trace_id, silent=True)) is not None:
            existing = next((a for a in t.info.assessments or []
                             if a.name == "user_rating" and getattr(a, "valid", True)
                             and getattr(a.source, "source_id", None) == username), None)
        if existing is not None:
            mlflow.override_feedback(trace_id=trace_id, assessment_id=existing.assessment_id, value=rating > 0,
                                     rationale=comment, source=source, metadata={"reasons": reasons or []})
        else:
            mlflow.log_feedback(trace_id=trace_id, name="user_rating", value=rating > 0, source=source,
                                rationale=comment, metadata={"reasons": reasons or []})
    except Exception as e:  # noqa: BLE001 - feedback is saved in Postgres regardless
        log.warning("could not attach feedback to trace %s: %s", trace_id, e)
