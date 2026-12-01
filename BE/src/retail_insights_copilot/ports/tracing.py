"""Tracing port: one trace per chat turn, across the API, the A2A agents and the MCP servers.

The core never calls a tracer directly: it uses the facade in observability.py (span, llm_span, continue_trace,
propagation_headers, ...), which delegates here. Adapters: MLflow, and `none` (tracing off). Others: Langfuse,
Arize Phoenix, any OpenTelemetry backend.

Vocabulary the core uses, which adapters map to their own:
  * span types   AGENT | TOOL | CHAT_MODEL | UNKNOWN
  * attributes   free-form, plus OpenTelemetry GenAI names for model calls: `gen_ai.request.model`
                 (set on CHAT_MODEL spans) and token usage via record_usage()
  * propagation  propagation_headers() returns a W3C `traceparent` carrier (plus adapter extras); another process
                 passes it to continue_trace() so its spans join the same trace

Contract:
  * Tracing must never break a turn: every method swallows its own errors (log them) and a tracer that isn't
    reachable at start() behaves like `none`.
  * span() / continue_trace() are context managers yielding a Span (or NO_SPAN). continue_trace() without a carrier
    yields NO_SPAN (no orphan traces from health checks or scripts).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import AbstractContextManager, contextmanager
from typing import Any, Protocol


class Span(Protocol):
    trace_id: str | None
    span_id: str | None

    def set_inputs(self, inputs: Any) -> None: ...
    def set_outputs(self, outputs: Any) -> None: ...
    def set_attribute(self, key: str, value: Any) -> None: ...
    def set_attributes(self, attributes: dict[str, Any]) -> None: ...
    def set_status(self, status: str) -> None: ...                  # "OK" | "ERROR"
    def record_exception(self, error: BaseException) -> None: ...


class _NoSpan:
    """Stand-in span when tracing is off: every method is a no-op."""
    trace_id = None
    span_id = None

    def __getattr__(self, _name):
        return lambda *a, **k: None


NO_SPAN: Span = _NoSpan()  # type: ignore[assignment]


@contextmanager
def no_span():
    yield NO_SPAN


class Tracer(ABC):
    """Abstract methods are what a tracing backend must do; the rest are optional capabilities (no-ops by default)."""

    @property
    def enabled(self) -> bool:
        return False

    def start(self, service: str) -> bool:
        """Once per process. Returns whether tracing is on (False if the backend is unreachable)."""
        return False

    # -- writing --------------------------------------------------------------------------------------------
    @abstractmethod
    def span(self, name: str, span_type: str = "UNKNOWN", inputs: Any = None, attributes: dict | None = None,
             experiment_id: str | None = None) -> AbstractContextManager[Span]:
        """A child of the active span, or a new trace. `experiment_id` (root spans only) sends the trace, and every
        span other services add to it, to that destination instead of the default (eval runs)."""

    @abstractmethod
    def continue_trace(self, carrier: dict | None, name: str, span_type: str = "UNKNOWN", inputs: Any = None,
                       attributes: dict | None = None) -> AbstractContextManager[Span]:
        """Continue a trace started in another process (`carrier` from its propagation_headers())."""

    @abstractmethod
    def propagation_headers(self) -> dict[str, str]:
        """The active trace context to send to another process ({} when there is none)."""

    def record_usage(self, span: Span, input_tokens: int, output_tokens: int) -> None:
        """Token usage of an LLM call, on its CHAT_MODEL span."""

    def annotate(self, attributes: dict) -> None:
        """Add attributes to the active span."""

    def tag_trace(self, *, tags: dict | None = None, session_id: str | None = None, user: str | None = None,
                  request_preview: str | None = None, response_preview: str | None = None) -> None:
        """Searchable trace-level fields: session = conversation, user = username."""

    def link_prompts(self, refs: list[dict], *, trace: bool = False) -> None:
        """Record the prompt versions ({name, version, source}) used by the active span (and the trace)."""

    # -- reading (admin screen) ---------------------------------------------------------------------------------
    def eval_experiment(self, experiment_id: str | None) -> str | None:
        """`experiment_id` if it is a valid destination for an eval run's traces, else None. Blocking."""
        return None

    def get_trace(self, trace_id: str) -> dict | None:
        """The trace as JSON for the admin screen: {trace_id, state, request_time, duration_ms, tags, token_usage,
        services, assessments, spans: [{span_id, parent_id, name, type, service, model, start_ms, duration_ms,
        status, status_message, inputs, outputs, token_usage, attributes, events}]}. Blocking."""
        return None

    def trace_url(self, trace_id: str) -> str | None:
        return None

    def session_url(self, session_id: str) -> str | None:
        return None

    def experiment_url(self) -> str | None:
        return None

    def log_feedback(self, trace_id: str, rating: int, username: str, reasons: list[str] | None = None,
                     comment: str | None = None) -> None:
        """Attach a user's 👍 (rating > 0) / 👎 to the trace. Blocking."""

    def flush(self) -> None:
        return None

    async def aclose(self) -> None:
        self.flush()
