"""The settings screen's API.

  GET /api/me/settings   the user's settings and the choices they can make (voices, languages, default focus, profiles,
                         notification channels set up on this deployment); the chat webhook is returned masked
  PUT /api/me/settings   a partial update; voices, default focus and default profile are checked against those choices,
                         a chat webhook against ALERT_WEBHOOK_HOSTS
  POST /api/me/settings/test-notification   send a test alert by email or to the chat webhook ({channel})

A save drops the session contexts of every workspace of the person (their prompt variables are rebuilt on the next
turn), so a new answer style or focus applies to the next question.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from insights_copilot.accounts.preferences import (
    STT_LANGUAGES,
    PreferenceRepository,
    Preferences,
    PreferencesPatch,
    live_voices,
    mask_webhook,
    scope_items,
    tts_voices,
)
from insights_copilot.accounts.router import COOKIE
from insights_copilot.alerts.notify import DeliveryError, webhook_allowed, webhook_hosts
from insights_copilot.config import settings
from insights_copilot.llm import chat_models
from insights_copilot.usecase import usecase

router = APIRouter(prefix="/api/me/settings", tags=["settings"])


def prefs(request: Request) -> PreferenceRepository:
    """The app's preference repository."""
    return request.app.state.preferences


async def _options(request: Request, user: dict) -> dict:
    s = settings()
    acc = await request.app.state.accounts.whoami(request.cookies.get(COOKIE, "")) or {}
    profiles = await request.app.state.accounts.profiles() if not acc.get("has_persona") else []
    return {"tts_voices": tts_voices(), "default_tts_voice": s.tts_voice,
            "live_voices": live_voices(), "default_live_voice": s.voice_agent_voice,
            "live_voice_enabled": bool(s.voice_agent_model),
            "stt_languages": [{"code": c, "name": n} for c, n in STT_LANGUAGES],
            # the default focus: one item of the user's data scope, named with the use case's own word for it
            "scope_unit": usecase().context.get("scope_unit") or "items",
            "scope_items": [{"id": x["id"], "name": x["name"]} for x in scope_items(user.get("scope") or [])],
            "profiles": [{"profile": p["profile"], "display_name": p["display_name"], "persona_name": p["persona_name"]}
                         for p in profiles],
            # the chat models the person can answer with (default first); grouped by provider in the UI
            "chat_models": chat_models(), "default_chat_model": s.llm_model,
            # notifications (alerts): which channels this deployment can deliver to
            "alerts_enabled": s.alerts_enabled, "email_available": s.email_enabled, "email": acc.get("email"),
            "webhook_hosts": webhook_hosts()}


def shown(p: Preferences) -> dict:
    """Settings as the screen gets them: the chat webhook masked."""
    return {**p.model_dump(), "alert_chat_webhook": mask_webhook(p.alert_chat_webhook)}


@router.get("")
async def get_settings(request: Request) -> dict:
    """The person's settings (the chat webhook masked) and the options each setting offers."""
    user = await request.app.state.current_user(request)
    return {"settings": shown(await prefs(request).get(user["user_id"])), "options": await _options(request, user)}


@router.put("")
async def put_settings(request: Request, body: PreferencesPatch) -> dict:
    """Save the settings given (only those); returns the settings as saved."""
    user = await request.app.state.current_user(request)
    patch = body.model_dump(exclude_unset=True)
    opts = await _options(request, user)
    if patch.get("tts_voice") and patch["tts_voice"] not in opts["tts_voices"]:
        raise HTTPException(422, f"Unknown read-aloud voice. Choose one of: {', '.join(opts['tts_voices'])}.")
    if patch.get("live_voice") and patch["live_voice"] not in opts["live_voices"]:
        raise HTTPException(422, f"Unknown live voice. Choose one of: {', '.join(opts['live_voices'])}.")
    if patch.get("focus_scope") and patch["focus_scope"] not in {x["id"] for x in opts["scope_items"]}:
        raise HTTPException(422, "The default focus must be within your data access.")
    if patch.get("default_profile") and patch["default_profile"] not in {p["profile"] for p in opts["profiles"]}:
        raise HTTPException(422, "Unknown profile.")
    if patch.get("chat_model") and patch["chat_model"] not in {m["id"] for m in opts["chat_models"]}:
        raise HTTPException(422, "Unknown chat model.")
    if patch.get("alert_chat_webhook") and not webhook_allowed(patch["alert_chat_webhook"].strip()):
        raise HTTPException(422, "The chat webhook must be an https link from your chat app's incoming webhooks ("
                                 + ", ".join(opts["webhook_hosts"]) + ").")
    if patch.get("alert_chat_webhook"):
        patch["alert_chat_webhook"] = patch["alert_chat_webhook"].strip()
    if "alert_email" in patch and patch["alert_email"] is None:
        patch.pop("alert_email")
    if patch.get("chat_model") == opts["default_chat_model"]:
        patch["chat_model"] = None                      # the default: follows LLM_MODEL_ID if an admin changes it
    for k in ("tts_voice", "live_voice", "focus_scope", "default_profile", "chat_model", "alert_chat_webhook"):
        if k in patch and not patch[k]:
            patch[k] = None
    if "custom_instructions" in patch:
        patch["custom_instructions"] = (patch["custom_instructions"] or "").strip() or None
    saved = await prefs(request).update(user["user_id"], patch)
    for uid in await prefs(request).account_users(user["user_id"]):     # prompt variables rebuilt on the next turn
        await request.app.state.sessions.clear(uid)
    return {"settings": shown(saved)}


class TestNotification(BaseModel):
    """Send a test alert notification on one channel (email or chat)."""

    channel: str


@router.post("/test-notification")
async def test_notification(request: Request, body: TestNotification) -> dict:
    """Send a test alert on a channel, so a person can see their email or chat channel works."""
    user = await request.app.state.current_user(request)
    if body.channel not in ("email", "chat"):
        raise HTTPException(422, "channel must be email or chat")
    try:
        sent_to = await request.app.state.alerts.send_test(user["user_id"], body.channel)
    except DeliveryError as e:
        raise HTTPException(422, str(e)) from e
    return {"sent_to": sent_to}
