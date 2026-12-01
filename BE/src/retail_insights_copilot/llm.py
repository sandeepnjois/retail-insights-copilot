"""How the core uses models: the configured LLM and embedding adapters (ports/llm.py, ports/embeddings.py).

    chat_model()   the agents' LangChain chat model (tool calling, streaming)
    complete()     one traced request -> Completion(text, model, usage): titles, suggestions, drafts
    embed/aembed   text -> vectors

Which provider serves them is `llm:` / `embeddings:` in config/infrastructure.yaml; nothing here names a vendor.
"""

from __future__ import annotations

from retail_insights_copilot import observability as obs
from retail_insights_copilot.infrastructure import infra
from retail_insights_copilot.ports.llm import Completion

__all__ = ["Completion", "aembed", "chat_model", "chat_model_id", "complete", "embed", "embedding_dimensions",
           "fast_model_id", "repair_tool_names"]


def chat_model(*, model: str | None = None, streaming: bool = False, temperature: float = 0):
    """LangChain chat model for the LangGraph agents."""
    return infra().llm.chat_model(model=model, streaming=streaming, temperature=temperature)


def chat_model_id() -> str:
    return infra().llm.chat_model_id


def fast_model_id() -> str:
    return infra().llm.fast_model_id


async def complete(agent: str, messages: list[dict], *, model: str | None = None, max_tokens: int | None = None,
                   temperature: float = 0, json_mode: bool = False) -> Completion:
    """One completion as a CHAT_MODEL span (inputs, output, model, token usage), so side calls count in the turn's
    tokens and cost too. Raises ports.llm.LLMError."""
    model = model or chat_model_id()
    with obs.span(f"{agent} · LLM", "CHAT_MODEL", inputs={"messages": messages},
                  attributes={"gen_ai.request.model": model, "agent": agent}) as sp:
        c = await infra().llm.complete(messages, model=model, max_tokens=max_tokens, temperature=temperature,
                                       json_mode=json_mode)
        sp.set_outputs({"role": "assistant", "content": c.text})
        obs.record_usage(sp, c.usage.input_tokens, c.usage.output_tokens)
        return c


def repair_tool_names(message, names: set[str]):
    """Fix tool-call names mangled by streaming. Some gateways (e.g. llmgateway.io in front of Anthropic models)
    repeat the function name in every streamed delta, and LangChain concatenates the deltas, so `ask_data_analyst`
    arrives as `ask_data_analystask_data_analyst...`; the provider then rejects it when the loop sends it back.
    A name that is a known tool's name repeated is set back to that name. Returns the same message."""
    if not names or not getattr(message, "tool_calls", None):
        return message

    def fixed(name: str) -> str:
        if not name or name in names:
            return name
        return next((n for n in names if len(name) % len(n) == 0 and name == n * (len(name) // len(n))), name)

    for tc in message.tool_calls:
        tc["name"] = fixed(tc["name"])
    for tc in message.additional_kwargs.get("tool_calls") or []:
        if isinstance(tc.get("function"), dict):
            tc["function"]["name"] = fixed(tc["function"].get("name", ""))
    return message


def embed(texts: list[str]) -> list[list[float]]:
    """Blocking embeddings (loaders)."""
    return infra().embeddings.embed(texts)


async def aembed(texts: list[str]) -> list[list[float]]:
    """Embeddings (services)."""
    return await infra().embeddings.aembed(texts)


def embedding_dimensions() -> int:
    return infra().embeddings.dimensions
