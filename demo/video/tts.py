"""Narration and spoken-question audio for the demo video, through the same LLM gateway speech endpoint the app's
read-aloud uses (the backend's own settings and key; the key is never printed or written anywhere).

Run from demo/video with the backend's environment:
    uv run --project ../../BE python tts.py script.json out/audio
script.json is a list of {"id", "text", "voice"?, "style"?}. Existing files are kept, so only changed lines cost a call
(delete a file to regenerate it). Writes <id>.wav and prints each clip's duration.
"""

from __future__ import annotations

import hashlib
import json
import sys
import wave
from pathlib import Path

import httpx

from retail_insights_copilot.api.voice import _gateway_headers
from retail_insights_copilot.config import settings

NARRATOR = "Leda"
STYLE = ("You are the narrator of a short product demo video for business leaders. Speak naturally and warmly, "
         "with quiet confidence and energy, at a relaxed conversational pace, like a person who enjoys showing "
         "something they built. No announcer voice.")


def synth(text: str, voice: str, style: str) -> bytes:
    s = settings()
    r = httpx.post(f"{s.llm_base_url}/audio/speech", headers=_gateway_headers(), timeout=120,
                   json={"model": s.tts_model, "voice": voice, "input": text, "instructions": style,
                         "response_format": "wav"})
    if r.status_code != 200:
        raise SystemExit(f"Speech synthesis failed ({r.status_code}): {r.text[:300]}")
    return r.content


def duration(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def main() -> None:
    script, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    report = {}
    for line in json.loads(script.read_text()):
        voice, style = line.get("voice", NARRATOR), line.get("style", STYLE)
        key = hashlib.sha1(f"{voice}|{style}|{line['text']}".encode()).hexdigest()[:10]
        wav, stamp = out / f"{line['id']}.wav", out / f"{line['id']}.key"
        if not (wav.exists() and stamp.exists() and stamp.read_text() == key):
            wav.write_bytes(synth(line["text"], voice, style))
            stamp.write_text(key)
        report[line["id"]] = round(duration(wav), 2)
        print(f"{line['id']:<24} {report[line['id']]:6.2f}s")
    (out / "durations.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
