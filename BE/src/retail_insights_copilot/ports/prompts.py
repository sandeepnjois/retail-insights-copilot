"""Prompt store port: where versioned prompt templates are fetched from.

The core (prompts/registry.py) owns caching, rendering and the fallback to the templates bundled in the repo; a store
only answers "what is the template for this name and alias right now?". Adapters: the MLflow Prompt Registry, and
`bundled` (no external registry: the repo's templates are always served). Others: Langfuse prompts, a database
table, a Git repository.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class StoredPrompt:
    template: str                  # text with {{variable}} placeholders
    version: str                   # the store's version id, e.g. "7"


class PromptStore(ABC):
    #: recorded in traces and message metadata as the prompt's `source`
    source: str = "store"

    @abstractmethod
    def get(self, full_name: str, alias: str) -> StoredPrompt | None:
        """The template `full_name` (e.g. copilot.data_analyst) at `alias`, or None if the store doesn't have it or
        is unreachable (the core then serves a cached or bundled copy). Blocking; never raises."""

    def ui_url(self, full_name: str | None = None) -> str | None:
        """Where people edit prompts (one prompt, or the whole registry), if the store has a UI."""
        return None

    async def aclose(self) -> None:
        return None
