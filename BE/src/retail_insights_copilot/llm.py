"""The one place that knows how we call LLMs (mirrors ai_engineering/common/llm.py).

Models are reached through llmgateway.io, an OpenAI-compatible gateway: the standard OpenAI /
LangChain clients pointed at `base_url` with the gateway key.
"""

from __future__ import annotations

import warnings

from langchain_openai import ChatOpenAI
from openai import AsyncOpenAI, OpenAI

from retail_insights_copilot.config import settings

# The gateway adds routing metadata to responses; silence the harmless serializer warning.
warnings.filterwarnings("ignore", message="Pydantic serializer warnings")


def _key() -> str:
    key = settings().llm_api_key
    if not key:
        raise RuntimeError("LLM_GATEWAY_API_KEY is not set. Add it to the repo-root .env (see .env.example).")
    return key


def chat_model(**kwargs) -> ChatOpenAI:
    """LangChain chat model for LangGraph agents."""
    s = settings()
    kwargs.setdefault("temperature", 0)
    return ChatOpenAI(model=s.llm_model, base_url=s.llm_base_url, api_key=_key(),
                      stream_usage=True, **kwargs)


def openai_client() -> OpenAI:
    return OpenAI(base_url=settings().llm_base_url, api_key=_key())


def async_openai_client() -> AsyncOpenAI:
    return AsyncOpenAI(base_url=settings().llm_base_url, api_key=_key())


def embed(texts: list[str]) -> list[list[float]]:
    """Sync embeddings (loaders)."""
    r = openai_client().embeddings.create(model=settings().embedding_model, input=texts)
    return [d.embedding for d in r.data]


async def aembed(texts: list[str]) -> list[list[float]]:
    """Async embeddings (services)."""
    r = await async_openai_client().embeddings.create(model=settings().embedding_model, input=texts)
    return [d.embedding for d in r.data]
