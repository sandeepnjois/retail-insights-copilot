"""Embeddings port: text -> vectors (SOP and file search, verified queries, the answer cache).

A separate port from the LLM because deployments often mix vendors (e.g. one provider's chat models with another's
embeddings). Changing the embedding model or its dimensions means re-embedding stored vectors (make db) and matching
the vector column sizes - the adapter only reports `dimensions` so the core can check it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class EmbeddingProvider(ABC):
    """Contract: one vector per input text, in order, each of length `dimensions`."""

    @property
    @abstractmethod
    def model_id(self) -> str: ...

    @property
    @abstractmethod
    def dimensions(self) -> int: ...

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]:
        """Blocking (loaders and scripts)."""

    @abstractmethod
    async def aembed(self, texts: list[str]) -> list[list[float]]:
        """Non-blocking (services)."""

    async def aclose(self) -> None:
        return None
