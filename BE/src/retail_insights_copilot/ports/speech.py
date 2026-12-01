"""Speech port: speech -> text for the composer, text -> speech for answers (api/voice.py)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class SpeechError(RuntimeError):
    """Transcription or synthesis failed. The message is safe to log, not necessarily to show."""


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None = None
    duration: float | None = None


class SpeechProvider(ABC):
    @abstractmethod
    async def transcribe(self, audio: bytes, *, filename: str, content_type: str) -> Transcript: ...

    @abstractmethod
    async def synthesize(self, text: str, *, instructions: str = "") -> bytes:
        """MP3 audio of `text`. `instructions` (tone, pace) is a hint; providers without style control ignore it."""

    async def aclose(self) -> None:
        return None
