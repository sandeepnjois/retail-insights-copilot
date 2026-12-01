"""Adapters that turn an optional service off: no tracing; no external prompt registry."""

from __future__ import annotations

from typing import Any

from retail_insights_copilot.ports.prompts import PromptStore, StoredPrompt
from retail_insights_copilot.ports.tracing import Tracer, no_span


class NoopTracer(Tracer):
    """tracing: none. Spans are no-ops; turns are still audited in the app database (app.tool_calls)."""

    def span(self, name: str, span_type: str = "UNKNOWN", inputs: Any = None, attributes: dict | None = None,
             experiment_id: str | None = None):
        return no_span()

    def continue_trace(self, carrier: dict | None, name: str, span_type: str = "UNKNOWN", inputs: Any = None,
                       attributes: dict | None = None):
        return no_span()

    def propagation_headers(self) -> dict[str, str]:
        return {}


class BundledPromptStore(PromptStore):
    """prompt_store: bundled. No external registry: every agent uses the templates in prompts/templates (edits need
    a deploy)."""
    source = "bundled"

    def get(self, full_name: str, alias: str) -> StoredPrompt | None:
        return None
