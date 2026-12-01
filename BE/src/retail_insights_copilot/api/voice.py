"""Voice: speech-to-text for the composer, text-to-speech for answers.

Both go through the speech port (ports/speech.py; `speech:` in config/infrastructure.yaml). Today: the
OpenAI-compatible gateway's /audio/transcriptions (STT_MODEL_ID) and /audio/speech (TTS_MODEL_ID, TTS_VOICE).

  POST /api/voice/transcribe           multipart audio (browser records 16 kHz mono WAV) -> {text, ...}
  POST /api/voice/speak                {message_id, part} -> audio/mpeg for one part of the answer

TTS only speaks the caller's own assistant messages (no arbitrary text), as a "speakable script":
citation ids, SOP reference brackets and markdown are removed, tables are summarised as "on screen",
and the script is split into parts so playback can start after the first part is synthesised.
"""

from __future__ import annotations

import logging
import re

from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from retail_insights_copilot.infrastructure import infra

router = APIRouter(prefix="/api/voice", tags=["voice"])
log = logging.getLogger("voice")

MAX_AUDIO_BYTES = 12 * 1024 * 1024        # ~6 min of 16 kHz mono WAV; the UI stops at 2 min
FIRST_PART_CHARS = 200                     # short first part = fast time-to-first-audio
PART_CHARS = 700                           # later parts are fetched while the previous one plays
TTS_INSTRUCTIONS = ("Speak like a clear, calm business analyst briefing a retail manager: professional, "
                    "friendly, moderate pace, natural pauses between points.")


def speakable(markdown: str) -> str:
    """Turn an answer's markdown into text that sounds right when read aloud."""
    t = markdown.replace("§§", "Sections ").replace("§", "Section ")
    lines, in_table = [], False
    for line in t.splitlines():
        if line.lstrip().startswith("|"):
            if not in_table:
                lines.append("The details are summarised in the table on screen.")
            in_table = True
            continue
        in_table = False
        lines.append(line)
    t = "\n".join(lines)
    t = re.sub(r"\[(?:[DSU]\d+)\]", "", t)                                 # [D1] [S2] [U1] citation chips
    t = re.sub(r"\[([^\]]*SOP-[A-Z]{2}-\d{3}[^\]]*)\]", "", t)             # [SOP-SM-001 Section 5.4]
    t = re.sub(r"^\s{0,3}#{1,6}\s*(.+)$", r"\1.", t, flags=re.M)          # headings -> spoken titles
    t = re.sub(r"^\s*[-*•]\s+", "", t, flags=re.M)                         # bullets
    t = re.sub(r"^\s*\d+\.\s+", "", t, flags=re.M)                         # numbered lists
    t = re.sub(r"[*_`]+", "", t)                                           # emphasis / code marks
    t = re.sub(r"\bSOP-([A-Z]{2})-0*(\d+)", r"S O P \1 \2", t)            # "SOP-SM-001" -> "S O P SM 1"
    t = t.replace("%", " percent").replace("≥", " at least ").replace("≤", " at most ")
    t = re.sub(r"\s+([.,;:])", r"\1", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\.\.+", ".", t)
    paras = [p.strip() for p in t.split("\n") if p.strip()]
    return "\n".join(p if p[-1] in ".!?:" else p + "." for p in paras)


def split_parts(text: str) -> list[str]:
    """Sentence-aligned parts: a short first part, then ~2x larger ones."""
    sentences = re.split(r"(?<=[.!?])\s+", text.replace("\n", " "))
    parts, cur, limit = [], "", FIRST_PART_CHARS
    for s in sentences:
        if cur and len(cur) + len(s) > limit:
            parts.append(cur.strip())
            cur, limit = "", PART_CHARS
        cur += " " + s
    if cur.strip():
        parts.append(cur.strip())
    return parts or [""]


async def _require_credit(request: Request, user: dict) -> None:
    """Voice isn't priced per call (see accounts/credits.py), but it stops when the day's credits are used up."""
    if user.get("metered", True) and (await request.app.state.credits.balance(user["user_id"])).exhausted:
        raise HTTPException(402, "You've used today's credits. Voice is back at midnight.")


@router.post("/transcribe")
async def transcribe(request: Request, audio: UploadFile) -> dict:
    """Speech -> text for the composer (the user reviews the text before sending)."""
    await _require_credit(request, await request.app.state.current_user(request))
    data = await audio.read()
    if not data:
        raise HTTPException(422, "Empty recording.")
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "Recording is too long.")
    try:
        t = await infra().speech.transcribe(data, filename=audio.filename or "speech.wav",
                                            content_type=audio.content_type or "audio/wav")
    except Exception as e:  # noqa: BLE001 - SpeechError, or the provider being unreachable
        log.warning("transcription failed: %s", e)
        raise HTTPException(502, "Transcription failed. Please try again.") from e
    return {"text": t.text, "language": t.language, "duration": t.duration}


class SpeakRequest(BaseModel):
    message_id: str
    part: int = Field(0, ge=0, le=50)
    # Read-along mode: the browser segments the rendered answer and asks for one sentence (or the rest of a
    # sentence after a click). It must consist of words from this message; it is never free text.
    text: str | None = Field(None, max_length=1200)


_WORD = re.compile(r"[a-z0-9]+")


def _from_message(text: str, message: str) -> bool:
    words = set(_WORD.findall(message.lower()))
    asked = _WORD.findall(text.lower())
    return bool(asked) and all(w in words for w in asked)


def spoken(sentence: str) -> str:
    """Speech-friendly form of one on-screen sentence (same rules as the full script)."""
    return speakable(sentence).replace("\n", " ").strip() or sentence


@router.post("/speak")
async def speak(request: Request, body: SpeakRequest) -> Response:
    """Text -> speech for one part of an answer the caller owns. Header X-Voice-Parts = number of parts."""
    user = await request.app.state.current_user(request)
    await _require_credit(request, user)
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute("""
            SELECT m.content FROM app.messages m JOIN app.conversations c USING (conversation_id)
            WHERE m.message_id = %s AND c.user_id = %s AND m.role = 'assistant' AND m.status = 'complete'""",
            (body.message_id, user["user_id"]))).fetchone()
    if not row:
        raise HTTPException(404, "Message not found.")
    text = "\n".join(b.get("text", "") for b in row["content"] if b.get("type") == "text")
    if body.text is not None:
        if not _from_message(body.text, text.replace("§", " Section ")):
            raise HTTPException(422, "Text is not part of this message.")
        parts, body.part = [spoken(body.text)], 0
    else:
        parts = split_parts(speakable(text))
    if body.part >= len(parts):
        raise HTTPException(416, "No such part.")
    try:
        audio = await infra().speech.synthesize(parts[body.part], instructions=TTS_INSTRUCTIONS)
    except Exception as e:  # noqa: BLE001
        log.warning("speech synthesis failed: %s", e)
        raise HTTPException(502, "Speech synthesis failed. Please try again.") from e
    return Response(audio, media_type="audio/mpeg",
                    headers={"X-Voice-Parts": str(len(parts)), "Cache-Control": "private, max-age=3600",
                             "Access-Control-Expose-Headers": "X-Voice-Parts"})
