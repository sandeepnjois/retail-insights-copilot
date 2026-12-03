"""The one place that knows how we call LLMs (mirrors ai_engineering/common/llm.py).

Models are reached through llmgateway.io, an OpenAI-compatible gateway: the standard OpenAI /
LangChain clients pointed at `base_url` with the gateway key.
"""

from __future__ import annotations

import warnings
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

import yaml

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


# The chat model of the turn being answered. The user picks it per message (CHAT_MODELS); the API sets it for the
# turn and passes it to the agents in the A2A message metadata (`llm_model`), so every agent answers with it.
_turn_model: ContextVar[str | None] = ContextVar("turn_model", default=None)


_BE_DIR = Path(__file__).resolve().parents[2]
_catalog_cache: dict = {"key": None, "models": []}


def catalog_path() -> Path:
    p = Path(settings().chat_models_file)
    return p if p.is_absolute() else _BE_DIR / p


def _catalog() -> list[dict]:
    """The chat-model catalog file, re-read when it changes."""
    path = catalog_path()
    try:
        key = (str(path), path.stat().st_mtime)
    except OSError:
        return []
    if _catalog_cache["key"] != key:
        data = yaml.safe_load(path.read_text()) or {}
        _catalog_cache.update(key=key, models=[m for m in data.get("models") or [] if m.get("id")])
    return _catalog_cache["models"]


def _bare(model_id: str) -> str:
    return model_id.split("/", 1)[-1]                      # "openai/gpt-4.1" and "gpt-4.1" are the same model


def chat_models() -> list[dict]:
    """The models a user may choose for a turn, default (LLM_MODEL_ID) first: [{id, label, group, default}]."""
    default = settings().llm_model
    listed = _catalog()
    own = next((m for m in listed if _bare(m["id"]) == _bare(default)), {})
    out = [{"id": default, "label": own.get("label") or _bare(default), "group": own.get("group") or "", "default": True}]
    out += [{"id": m["id"], "label": m.get("label") or m["id"], "group": m.get("group") or "", "default": False}
            for m in listed if _bare(m["id"]) != _bare(default)]
    return out


def catalog_prices() -> dict[str, tuple[float, float]]:
    """USD per 1M tokens (input, output) for the catalog's models; LLM_PRICING overrides them."""
    out = {}
    for m in _catalog():
        p = m.get("price") or {}
        if "input" in p and "output" in p:
            out[m["id"]] = (float(p["input"]), float(p["output"]))
    return out


def resolve_model(requested: str | None) -> str:
    """The model for a turn: the requested one if it is offered, the default when none is asked for."""
    if not requested:
        return settings().llm_model
    if requested not in {m["id"] for m in chat_models()}:
        raise ValueError(f"Model '{requested}' is not available.")
    return requested


def active_model() -> str:
    """The chat model of the current turn (the default outside a turn)."""
    return _turn_model.get() or settings().llm_model


@contextmanager
def use_model(model: str | None):
    """Answer the current turn with `model` (an unknown or missing model falls back to the default)."""
    try:
        chosen = resolve_model(model)
    except ValueError:
        chosen = settings().llm_model
    token = _turn_model.set(chosen)
    try:
        yield chosen
    finally:
        _turn_model.reset(token)


def chat_model(**kwargs) -> ChatOpenAI:
    """LangChain chat model for LangGraph agents: the current turn's model."""
    s = settings()
    kwargs.setdefault("temperature", 0)
    return ChatOpenAI(model=active_model(), base_url=s.llm_base_url, api_key=_key(),
                      stream_usage=True, **kwargs)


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
