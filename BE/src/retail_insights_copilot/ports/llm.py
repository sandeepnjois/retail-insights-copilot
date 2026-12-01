"""LLM port: the chat models agents reason with, and one-shot completions for small side tasks.

Two shapes, because the core uses LLMs two ways:
  * chat_model()  a LangChain chat model with tool calling and streaming, for the LangGraph agents. LangChain's
                  BaseChatModel is itself vendor-neutral (OpenAI, Azure OpenAI, Bedrock, Vertex, Anthropic, Ollama
                  all implement it), so an adapter just returns the right one.
  * complete()    one request -> text + token usage, for titles, suggestions, summaries and drafts. Returns plain
                  dataclasses so no SDK type leaks into the core.

Tracing and credit charging are done by the core around these calls (llm.py), not by adapters.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel


class LLMError(RuntimeError):
    """A completion failed (provider error, bad credentials, timeout). The message is safe to log."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class Completion:
    text: str
    model: str                       # the model id as requested (the id LLM_PRICING prices), not a provider alias
    usage: Usage = field(default_factory=Usage)


class LLMProvider(ABC):
    """Chat models.

    Contract:
      * chat_model_id is the default model for agents and answers; fast_model_id serves small, frequent side calls
        (follow-up suggestions) and may equal chat_model_id.
      * chat_model() returns a model that supports bind_tools() and astream(), and reports token usage on its
        messages (usage_metadata), including when streaming.
      * complete() raises LLMError on failure; json_mode is a hint (adapters whose provider has no JSON mode ignore
        it - callers parse tolerantly).
    """

    @property
    @abstractmethod
    def chat_model_id(self) -> str: ...

    @property
    def fast_model_id(self) -> str:
        return self.chat_model_id

    @abstractmethod
    def chat_model(self, *, model: str | None = None, streaming: bool = False,
                   temperature: float = 0) -> BaseChatModel: ...

    @abstractmethod
    async def complete(self, messages: list[dict], *, model: str | None = None, max_tokens: int | None = None,
                       temperature: float = 0, json_mode: bool = False) -> Completion:
        """`messages` are OpenAI-style dicts: [{"role": "system" | "user" | "assistant", "content": str}, ...]."""

    async def aclose(self) -> None:
        return None
