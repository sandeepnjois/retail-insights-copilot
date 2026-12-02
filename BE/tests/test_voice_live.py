"""Live voice agent (api/voice_live.py): the checks that don't need the realtime service."""

from __future__ import annotations

import pytest

from retail_insights_copilot.api.voice_live import LiveCall, origin_ok, speech_parts
from retail_insights_copilot.config import Settings


@pytest.mark.parametrize("origin, ok", [
    (None, True),                                    # non-browser clients send no Origin
    ("http://localhost:5173", True), ("http://127.0.0.1:8010", True),
    ("https://quiet-river-1234.trycloudflare.com", True),
    ("https://evil.example.com", False), ("http://localhost.evil.com", False),
])
def test_websocket_origin_is_checked(origin, ok, monkeypatch):
    monkeypatch.delenv("SHARE_HOSTS", raising=False)
    assert origin_ok(origin) is ok


def test_share_hosts_are_allowed(monkeypatch):
    monkeypatch.setenv("SHARE_HOSTS", "copilot.example.com")
    assert origin_ok("https://copilot.example.com")


def test_realtime_url_follows_the_gateway():
    assert Settings(llm_base_url="https://api.llmgateway.io/v1").realtime_url == "wss://api.llmgateway.io/v1/realtime"
    assert Settings(llm_base_url="http://localhost:4000/v1/").realtime_url == "ws://localhost:4000/v1/realtime"


def test_speech_is_read_in_sentence_aligned_parts():
    text = " ".join(f"Sentence number {i} says something about the stores." for i in range(30))
    parts = speech_parts(text, limit=200)
    assert len(parts) > 1 and all(len(p) <= 200 for p in parts)
    assert " ".join(parts) == text
    assert speech_parts("") == []
    assert speech_parts("One long sentence " * 40) == [("One long sentence " * 40).strip()]   # never split mid-sentence


def test_only_the_part_requested_now_is_spoken():
    call = LiveCall.__new__(LiveCall)
    call.asking_part = "3"
    assert not call.ours({"id": "r1"})                                          # the model replying on its own
    assert not call.ours({"id": "r1", "metadata": {"tag": "other", "part": "3"}})
    assert not call.ours({"id": "r2", "metadata": {"tag": "ric-speak", "part": "2"}})   # an older part
    assert call.ours({"id": "r3", "metadata": {"tag": "ric-speak", "part": "3"}})
    call.asking_part = None                                                     # barge-in voided it
    assert not call.ours({"id": "r3", "metadata": {"tag": "ric-speak", "part": "3"}})
    assert LiveCall.a_read({"metadata": {"tag": "ric-speak"}}) and not LiveCall.a_read({})


def test_gemini_speech_models_get_wav():
    assert Settings(tts_model="gemini-3.8-flash-lite-tts", tts_format="").tts_audio_format == "wav"
    assert Settings(tts_model="gpt-4o-mini-tts", tts_format="").tts_audio_format == "mp3"
    assert Settings(tts_model="gpt-4o-mini-tts", tts_format="wav").tts_audio_format == "wav"
