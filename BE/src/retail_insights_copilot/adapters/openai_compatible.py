"""OpenAI-compatible endpoints: chat models, embeddings and speech.

Serves any endpoint that speaks the OpenAI API: LLM gateways (llmgateway.io, LiteLLM, Portkey, OpenRouter), OpenAI,
vLLM, Ollama, LM Studio, Together, Groq. Models are named as the endpoint names them (e.g. openai/gpt-4.1 on a gateway).

    llm         ChatOpenAI (LangChain) for agents; the OpenAI SDK for one-shot completions
    embeddings  POST {base_url}/embeddings
    speech      POST {base_url}/audio/transcriptions, {base_url}/audio/speech

The API key is checked when a call is made, not at construction, so services that never call a model start
without one.
"""

from __future__ import annotations

import warnings
from functools import cached_property

import httpx

from retail_insights_copilot.ports.embeddings import EmbeddingProvider
from retail_insights_copilot.ports.llm import Completion, LLMError, LLMProvider, Usage
from retail_insights_copilot.ports.speech import SpeechError, SpeechProvider, Transcript

# Gateways add routing metadata to responses; silence the harmless pydantic serializer warning.
warnings.filterwarnings("ignore", message="Pydantic serializer warnings")


class _Endpoint:
    def __init__(self, base_url: str, api_key: str):
        self.base_url = (base_url or "").rstrip("/")
        self._api_key = api_key or ""

    @property
    def api_key(self) -> str:
        if not self._api_key:
            raise LLMError("No API key for the OpenAI-compatible endpoint. Set LLM_GATEWAY_API_KEY in the repo-root "
                           ".env (see .env.example) or `api_key` in config/infrastructure.yaml.")
        return self._api_key

    @cached_property
    def sync_client(self):
        from openai import OpenAI

        return OpenAI(base_url=self.base_url, api_key=self.api_key)

    @cached_property
    def async_client(self):
        from openai import AsyncOpenAI

        return AsyncOpenAI(base_url=self.base_url, api_key=self.api_key)


class OpenAICompatibleLLM(LLMProvider):
    def __init__(self, base_url: str, api_key: str = "", chat_model: str = "openai/gpt-4.1", fast_model: str = ""):
        self._ep = _Endpoint(base_url, api_key)
        self._chat = chat_model
        self._fast = fast_model or chat_model

    @property
    def chat_model_id(self) -> str:
        return self._chat

    @property
    def fast_model_id(self) -> str:
        return self._fast

    def chat_model(self, *, model: str | None = None, streaming: bool = False, temperature: float = 0):
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=model or self._chat, base_url=self._ep.base_url, api_key=self._ep.api_key,
                          temperature=temperature, streaming=streaming, stream_usage=True)

    async def complete(self, messages: list[dict], *, model: str | None = None, max_tokens: int | None = None,
                       temperature: float = 0, json_mode: bool = False) -> Completion:
        kwargs: dict = {"model": model or self._chat, "messages": messages, "temperature": temperature}
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            r = await self._ep.async_client.chat.completions.create(**kwargs)
        except LLMError:
            raise
        except Exception as e:  # noqa: BLE001 - the port's error type, never the SDK's
            raise LLMError(f"{type(e).__name__}: {e}") from e
        u = getattr(r, "usage", None)
        return Completion(text=(r.choices[0].message.content or "") if r.choices else "",
                          model=kwargs["model"],
                          usage=Usage(int(getattr(u, "prompt_tokens", 0) or 0), int(getattr(u, "completion_tokens", 0) or 0)))

    async def aclose(self) -> None:
        if "async_client" in self._ep.__dict__:
            await self._ep.async_client.close()


class OpenAICompatibleEmbeddings(EmbeddingProvider):
    def __init__(self, base_url: str, api_key: str = "", model: str = "openai/text-embedding-3-small",
                 dimensions: int | str = 1536):
        self._ep = _Endpoint(base_url, api_key)
        self._model = model
        self._dims = int(dimensions)

    @property
    def model_id(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dims

    def embed(self, texts: list[str]) -> list[list[float]]:
        r = self._ep.sync_client.embeddings.create(model=self._model, input=texts)
        return [d.embedding for d in r.data]

    async def aembed(self, texts: list[str]) -> list[list[float]]:
        r = await self._ep.async_client.embeddings.create(model=self._model, input=texts)
        return [d.embedding for d in r.data]

    async def aclose(self) -> None:
        if "async_client" in self._ep.__dict__:
            await self._ep.async_client.close()


class OpenAICompatibleSpeech(SpeechProvider):
    def __init__(self, base_url: str, api_key: str = "", stt_model: str = "whisper-1",
                 tts_model: str = "gpt-4o-mini-tts", tts_voice: str = "coral"):
        self._ep = _Endpoint(base_url, api_key)
        self.stt_model, self.tts_model, self.tts_voice = stt_model, tts_model, tts_voice

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._ep.api_key}"}

    async def transcribe(self, audio: bytes, *, filename: str, content_type: str) -> Transcript:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(f"{self._ep.base_url}/audio/transcriptions", headers=self._headers(),
                                  data={"model": self.stt_model}, files={"file": (filename, audio, content_type)})
        if r.status_code != 200:
            raise SpeechError(f"transcription failed: HTTP {r.status_code} {r.text[:200]}")
        body = r.json()
        return Transcript((body.get("text") or "").strip(), body.get("language"), body.get("duration"))

    async def synthesize(self, text: str, *, instructions: str = "") -> bytes:
        payload = {"model": self.tts_model, "voice": self.tts_voice, "input": text, "response_format": "mp3"}
        if instructions:
            payload["instructions"] = instructions
        async with httpx.AsyncClient(timeout=90) as client:
            r = await client.post(f"{self._ep.base_url}/audio/speech", headers=self._headers(), json=payload)
        if r.status_code != 200:
            raise SpeechError(f"speech synthesis failed: HTTP {r.status_code} {r.text[:200]}")
        return r.content
