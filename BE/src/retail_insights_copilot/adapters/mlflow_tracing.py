"""MLflow tracing: one MLflow trace per chat turn, spanning every process the turn touches.

Each process exports its own spans to the same MLflow server, which joins them by trace id. Cross-process context is
a W3C `traceparent` (A2A message metadata, MCP request `_meta`), plus `mlflow_experiment_id` when an eval run sends
its traces to its own experiment.

Spans are created explicitly by the core (observability.py), not by LangChain autolog: autolog's inline tracer lets
each LangGraph step nest under the previous one, and cross-service spans could not attach to the tool call that
made them.

If the tracking server is not configured or not reachable at start(), tracing is off for the process and every
method is a no-op.
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

from retail_insights_copilot.ports.tracing import NO_SPAN, Span, Tracer

log = logging.getLogger("observability")

EXPERIMENT_KEY = "mlflow_experiment_id"         # carrier key next to `traceparent`
_SPAN_TYPES = {"AGENT", "TOOL", "CHAT_MODEL", "UNKNOWN", "LLM", "CHAIN", "RETRIEVER", "PARSER", "EMBEDDING"}
_INTERNAL_ATTRS = ("mlflow.", "service")


def _jsonable(v: Any) -> Any:
    try:
        json.dumps(v)
        return v
    except TypeError:
        return json.loads(json.dumps(v, default=str))


class MlflowTracer(Tracer):
    def __init__(self, tracking_uri: str = "", experiment: str = "retail-insights-copilot", ui_url: str = ""):
        self.tracking_uri = (tracking_uri or "").rstrip("/")
        self.experiment = experiment
        self.ui_base = (ui_url or tracking_uri or "").rstrip("/")
        self._enabled = False
        self._experiment_id: str | None = None
        self._service = ""
        self._destination: ContextVar[str | None] = ContextVar("trace_experiment", default=None)
        # MLflow's own context-from-headers helper registers a placeholder for the remote trace and removes it when
        # its block exits. For an async server that breaks twice: spans are exported by a background processor and
        # are dropped if the placeholder is gone by then (-> flush before leaving), and parallel requests in one trace
        # (several MCP tool calls at once) share the placeholder (-> reference-count it).
        self._remote_refs: dict[int, int] = {}
        self._remote_lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def start(self, service: str) -> bool:
        import mlflow

        self._service = service
        if not self.tracking_uri:
            mlflow.tracing.disable()
            log.info("[%s] tracing off (no MLflow tracking URI)", service)
            return False
        try:   # fail fast: the MLflow client retries for minutes against a server that is down
            urllib.request.urlopen(f"{self.tracking_uri}/health", timeout=2)
        except Exception as e:  # noqa: BLE001
            mlflow.tracing.disable()
            log.warning("[%s] tracing off: MLflow not reachable at %s (%s)", service, self.tracking_uri, e)
            return False
        try:
            mlflow.set_tracking_uri(self.tracking_uri)
            try:
                exp = mlflow.set_experiment(self.experiment)
            except Exception:  # noqa: BLE001 - another service created it at the same moment
                exp = mlflow.set_experiment(self.experiment)
        except Exception as e:  # noqa: BLE001
            mlflow.tracing.disable()
            log.warning("[%s] tracing off: %s", service, e)
            return False
        self._enabled, self._experiment_id = True, exp.experiment_id
        log.info("[%s] tracing to MLflow %s (experiment %s)", service, self.tracking_uri, self.experiment)
        return True

    # -- spans ------------------------------------------------------------------------------------------------------
    @staticmethod
    def _attributes(attributes: dict | None) -> dict:
        from mlflow.tracing.constant import SpanAttributeKey

        attrs = dict(attributes or {})
        if model := attrs.pop("gen_ai.request.model", None):      # OpenTelemetry GenAI name -> MLflow's
            attrs[SpanAttributeKey.MODEL] = model
        return attrs

    @contextmanager
    def span(self, name: str, span_type: str = "UNKNOWN", inputs: Any = None, attributes: dict | None = None,
             experiment_id: str | None = None):
        if not self._enabled:
            yield NO_SPAN
            return
        import mlflow

        kwargs = {}
        if experiment_id:
            from mlflow.entities.trace_location import MlflowExperimentLocation
            kwargs["trace_destination"] = MlflowExperimentLocation(experiment_id)
        token = self._destination.set(experiment_id) if experiment_id else None
        try:
            with mlflow.start_span(name, span_type=span_type if span_type in _SPAN_TYPES else "UNKNOWN",
                                   attributes={"service": self._service, **self._attributes(attributes)},
                                   **kwargs) as sp:
                if inputs is not None:
                    sp.set_inputs(inputs)
                yield sp
        finally:
            if token is not None:
                self._destination.reset(token)

    def record_usage(self, span: Span, input_tokens: int, output_tokens: int) -> None:
        if span is NO_SPAN or not self._enabled:
            return
        from mlflow.tracing.constant import SpanAttributeKey

        span.set_attribute(SpanAttributeKey.CHAT_USAGE, {"input_tokens": input_tokens, "output_tokens": output_tokens,
                                                         "total_tokens": input_tokens + output_tokens})

    def annotate(self, attributes: dict) -> None:
        if not self._enabled:
            return
        import mlflow

        if (sp := mlflow.get_current_active_span()) is not None:
            sp.set_attributes(attributes)

    def tag_trace(self, *, tags: dict | None = None, session_id: str | None = None, user: str | None = None,
                  request_preview: str | None = None, response_preview: str | None = None) -> None:
        if not self._enabled:
            return
        import mlflow

        try:
            mlflow.update_current_trace(tags={k: str(v) for k, v in (tags or {}).items() if v is not None},
                                        session_id=session_id, user=user, request_preview=request_preview,
                                        response_preview=response_preview)
        except Exception as e:  # noqa: BLE001 - never fail a turn over trace metadata
            log.debug("update_current_trace failed: %s", e)

    def link_prompts(self, refs: list[dict], *, trace: bool = False) -> None:
        """Registry prompt versions are linked (the MLflow prompt page then lists the traces that used each version);
        bundled fallbacks show in the span attribute `prompts`."""
        if not self._enabled or not refs:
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

    # -- propagation across services --------------------------------------------------------------------------------
    def propagation_headers(self) -> dict[str, str]:
        if not self._enabled:
            return {}
        import mlflow
        from mlflow.tracing import get_tracing_context_headers_for_http_request

        if mlflow.get_current_active_span() is None:
            return {}
        headers = get_tracing_context_headers_for_http_request()
        if exp := self._destination.get():
            headers[EXPERIMENT_KEY] = exp
        return headers

    def _acquire_remote(self, otel_trace_id: int, experiment_id: str | None = None) -> bool:
        from mlflow.entities.trace_info import TraceInfo, TraceState
        from mlflow.entities.trace_location import TraceLocation
        from mlflow.tracing.trace_manager import InMemoryTraceManager
        from mlflow.tracing.utils import generate_mlflow_trace_id_from_otel_trace_id

        manager = InMemoryTraceManager.get_instance()
        with self._remote_lock:
            n = self._remote_refs.get(otel_trace_id, 0)
            if n == 0:
                trace_id = generate_mlflow_trace_id_from_otel_trace_id(otel_trace_id)
                with manager.get_trace(trace_id) as existing:
                    if existing is not None and not existing.is_remote_trace:
                        return False          # the trace started in this very process: nothing to manage
                location = TraceLocation.from_experiment_id(experiment_id) if experiment_id else None
                manager.register_trace(otel_trace_id, TraceInfo(trace_id=trace_id, trace_location=location,
                                                                request_time=None, state=TraceState.IN_PROGRESS),
                                       is_remote_trace=True)
            self._remote_refs[otel_trace_id] = n + 1
            return True

    def _release_remote(self, otel_trace_id: int) -> None:
        from mlflow.tracing.trace_manager import InMemoryTraceManager

        with self._remote_lock:
            n = self._remote_refs.get(otel_trace_id, 0) - 1
            if n > 0:
                self._remote_refs[otel_trace_id] = n
                return
            self._remote_refs.pop(otel_trace_id, None)
            InMemoryTraceManager.get_instance().pop_trace(otel_trace_id)

    @contextmanager
    def continue_trace(self, carrier: dict | None, name: str, span_type: str = "UNKNOWN", inputs: Any = None,
                       attributes: dict | None = None):
        traceparent = (carrier or {}).get("traceparent")
        if not self._enabled or not traceparent:
            yield NO_SPAN
            return
        from mlflow.tracing.provider import get_context_api, get_current_otel_span, provider
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

        token = get_context_api().attach(TraceContextTextMapPropagator().extract({"traceparent": traceparent}))
        otel_trace_id = get_current_otel_span().get_span_context().trace_id
        experiment = str((carrier or {}).get(EXPERIMENT_KEY) or "") or None
        managed = self._acquire_remote(otel_trace_id, experiment)
        exp_token = self._destination.set(experiment) if experiment else None    # pass it on (agent -> MCP)
        try:
            with self.span(name, span_type, inputs, attributes) as sp:
                yield sp
        finally:
            if exp_token is not None:
                self._destination.reset(exp_token)
            try:
                provider.get().force_flush()   # hand ended spans to the exporter while the trace is registered
            except Exception as e:  # noqa: BLE001
                log.debug("span flush failed: %s", e)
            if managed:
                self._release_remote(otel_trace_id)
            get_context_api().detach(token)

    def flush(self) -> None:
        if not self._enabled:
            return
        try:
            from mlflow.tracing.provider import provider

            provider.get().force_flush()
        except Exception as e:  # noqa: BLE001
            log.debug("flush failed: %s", e)

    # -- reading (admin screen, eval) ------------------------------------------------------------------------------
    def eval_experiment(self, experiment_id: str | None) -> str | None:
        """Only experiments tagged eval_type=regression, so a request header can't send traces anywhere else."""
        if not self._enabled or not experiment_id or not str(experiment_id).isdigit():
            return None
        return _eval_experiment(str(experiment_id))

    def get_trace(self, trace_id: str) -> dict | None:
        if not self._enabled:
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
            out_spans.append({
                "span_id": s.span_id, "parent_id": s.parent_id, "name": s.name, "type": s.span_type or "UNKNOWN",
                "service": attrs.get("service"), "model": attrs.get("mlflow.llm.model"),
                "start_ms": round((s.start_time_ns - t0) / 1e6, 1),
                "duration_ms": round(((s.end_time_ns or s.start_time_ns) - s.start_time_ns) / 1e6, 1),
                "status": getattr(s.status.status_code, "value", str(s.status.status_code)),
                "status_message": s.status.description or None,
                "inputs": _jsonable(s.inputs), "outputs": _jsonable(s.outputs),
                "token_usage": attrs.get("mlflow.chat.tokenUsage"),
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
        }

    def _ui(self, path: str) -> str | None:
        if not self.ui_base or not self._experiment_id:
            return None
        return f"{self.ui_base}/#/experiments/{self._experiment_id}/{path}"

    def experiment_url(self) -> str | None:
        return self._ui("traces")

    def trace_url(self, trace_id: str) -> str | None:
        return self._ui(f"traces/{trace_id}")

    def session_url(self, session_id: str) -> str | None:
        return self._ui(f"chat-sessions/{session_id}")

    def log_feedback(self, trace_id: str, rating: int, username: str, reasons: list[str] | None = None,
                     comment: str | None = None) -> None:
        """One assessment per user; a changed vote updates it."""
        if not self._enabled or not trace_id:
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


@lru_cache(maxsize=256)
def _eval_experiment(experiment_id: str) -> str | None:
    from mlflow import MlflowClient

    try:
        exp = MlflowClient().get_experiment(experiment_id)
    except Exception:  # noqa: BLE001
        return None
    return exp.experiment_id if exp.lifecycle_stage == "active" and exp.tags.get("eval_type") == "regression" else None
