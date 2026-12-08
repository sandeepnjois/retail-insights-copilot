"""User settings & personalisation (app.user_preferences, migration 016).

    whose row       the account (the person) holds everything but focus_scope; the workspace (one role,
                    <account>~<profile>) holds focus_scope. A seeded user is both, so it is one row.
    where they act  prompts       {{user_preferences}}: answer style, number format, default focus, custom instructions
                    voice         read-aloud voice, dictation language, live-voice voice
                    answer cache  a non-default answer style is part of the cache key (fingerprint)
                    UI            theme, density, font, text size, reading speed, auto read-aloud, show SQL

Custom instructions are the user's own text: they shape how answers are written and are framed in the prompt as
preferences that never change the ground rules, data access or citations.

Nothing here knows the use case. The default focus is one item of the user's data scope (whatever the use case calls
its scope unit: `scope_unit` in the use-case profile); the words that mean "the whole scope" are `scope_wide_terms`.
"""

from __future__ import annotations

import hashlib
import re
from typing import Literal

from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field, field_validator

from insights_copilot.config import settings

ACCOUNT_FIELDS = ("theme", "density", "font_family", "font_size", "response_style", "number_format",
                  "custom_instructions", "show_sql", "stt_language", "tts_voice", "tts_speed", "auto_read_aloud",
                  "live_voice", "default_profile", "chat_model",
                  # notifications (alerts): personal, so they follow the person into every role
                  "alert_email", "alert_chat_webhook", "quiet_hours_start", "quiet_hours_end")
WORKSPACE_FIELDS = ("focus_scope",)

# Dictation languages offered (speech-to-text detects the language when "auto")
STT_LANGUAGES = [("auto", "Detect automatically"), ("en", "English"), ("es", "Spanish"), ("fr", "French"),
                 ("de", "German"), ("pt", "Portuguese"), ("it", "Italian"), ("nl", "Dutch"), ("hi", "Hindi"),
                 ("zh", "Chinese"), ("ja", "Japanese"), ("ko", "Korean"), ("ar", "Arabic")]


class Preferences(BaseModel):
    theme: Literal["system", "light", "dark"] = "system"
    density: Literal["comfortable", "compact"] = "comfortable"
    font_family: Literal["default", "system", "serif"] = "default"
    font_size: Literal["small", "medium", "large"] = "medium"
    response_style: Literal["concise", "balanced", "detailed"] = "balanced"
    number_format: Literal["full", "compact"] = "full"
    custom_instructions: str = Field("", max_length=1500)
    show_sql: bool = False
    stt_language: str = Field("auto", pattern=r"^(auto|[a-z]{2,3}(-[A-Z]{2})?)$")
    tts_voice: str | None = None
    tts_speed: float = Field(1.0, ge=0.75, le=1.5)
    auto_read_aloud: bool = False
    live_voice: str | None = None
    default_profile: str | None = None
    chat_model: str | None = Field(None, max_length=120)      # None = the default model (LLM_MODEL_ID)
    focus_scope: str | None = Field(None, max_length=40)
    alert_email: bool = True                                   # alerts that list email are emailed to the account
    alert_chat_webhook: str | None = Field(None, max_length=500)   # a chat channel's incoming webhook (https)
    quiet_hours_start: int | None = Field(None, ge=0, le=23)   # local hours: email / chat held until the end
    quiet_hours_end: int | None = Field(None, ge=0, le=23)

    @field_validator("custom_instructions", mode="before")
    @classmethod
    def _text(cls, v):
        return (v or "").strip()


class PreferencesPatch(BaseModel):
    """A partial update from the settings screen: only the fields sent change."""
    model_config = {"extra": "forbid"}
    theme: Literal["system", "light", "dark"] | None = None
    density: Literal["comfortable", "compact"] | None = None
    font_family: Literal["default", "system", "serif"] | None = None
    font_size: Literal["small", "medium", "large"] | None = None
    response_style: Literal["concise", "balanced", "detailed"] | None = None
    number_format: Literal["full", "compact"] | None = None
    custom_instructions: str | None = Field(None, max_length=1500)
    show_sql: bool | None = None
    stt_language: str | None = Field(None, pattern=r"^(auto|[a-z]{2,3}(-[A-Z]{2})?)$")
    tts_voice: str | None = None
    tts_speed: float | None = Field(None, ge=0.75, le=1.5)
    auto_read_aloud: bool | None = None
    live_voice: str | None = None
    default_profile: str | None = None
    chat_model: str | None = Field(None, max_length=120)
    focus_scope: str | None = Field(None, max_length=40)
    alert_email: bool | None = None
    alert_chat_webhook: str | None = Field(None, max_length=500)
    quiet_hours_start: int | None = Field(None, ge=0, le=23)
    quiet_hours_end: int | None = Field(None, ge=0, le=23)


def mask_webhook(url: str | None) -> str | None:
    """A chat webhook URL as the settings screen shows it: the host and the last characters (the URL is a secret)."""
    if not url:
        return None
    from urllib.parse import urlparse
    return f"https://{urlparse(url).hostname or ''}/…{url[-4:]}"


def tts_voices() -> list[str]:
    s = settings()
    return list(dict.fromkeys([s.tts_voice, *[v.strip() for v in s.tts_voices.split(",") if v.strip()]]))


def live_voices() -> list[str]:
    s = settings()
    return list(dict.fromkeys([s.voice_agent_voice, *[v.strip() for v in s.voice_agent_voices.split(",") if v.strip()]]))


# -- what reaches the prompts ------------------------------------------------------------------------------------
STYLE_TEXT = {
    "concise": "CONCISE. At most two sentences with the headline figure, then up to three short bullets. No section "
               "headings, no recommended-actions section unless asked.",
    "balanced": "",
    "detailed": "DETAILED. The direct answer first, then sections with headings for the drivers, the comparison that "
                "matters and the recommended actions.",
}
NUMBER_TEXT = {
    "full": "",
    "compact": "COMPACT. Write large amounts and counts compactly: 12.3k, 1.2M (with the currency symbol when it is "
               "money); percentages and numbers under 1,000 stay as they are.",
}


def scope_items(scope: list[dict]) -> list[dict]:
    """The user's data scope (user["scope"]: generic items {id, name, group_id, group_name, attrs}) as match items
    {id, name, terms}. `terms` are every text value of the item, so a question that mentions any of them (the id, the
    name, an attribute, a shared group name) says what it is about."""
    out = []
    for r in scope or []:
        rid = str(r.get("id") or "")
        if not rid:
            continue
        values = [r.get("name"), r.get("group_id"), r.get("group_name"), *(r.get("attrs") or {}).values()]
        terms = {str(v).strip() for v in values if isinstance(v, str) and len(str(v).strip()) >= 3}
        out.append({"id": rid, "name": str(r.get("name") or ""), "terms": sorted(terms | {rid})})
    return out


def prompt_text(p: Preferences, items: list[dict], unit: str = "items") -> str:
    """{{user_preferences}}: this user's settings for how answers are written (empty = none set). They override the
    default length, layout and number style; never the ground rules, data access or citations."""
    lines = []
    if t := STYLE_TEXT.get(p.response_style):
        lines.append(f"- Length: {t}")
    if t := NUMBER_TEXT.get(p.number_format):
        lines.append(f"- Numbers: {t}")
    if focus := focus_of(p, items):
        lines.append(f"- Default focus: {focus['label']}. When a question names none of the user's {unit} and doesn't "
                     f"ask about all of them or a comparison between them, it is about {focus['label']} only: ask "
                     f"the agents about {focus['id']} and say in your answer that it covers {focus['id']}.")
    if p.custom_instructions:
        lines.append("- Their own instructions on how to write answers:\n" + "\n".join(
            f"  > {line}" for line in p.custom_instructions.splitlines() if line.strip()))
    if not lines:
        return ""
    return ("## This user's settings\nThey chose these in Settings. They override the default length, layout and "
            "number style above. They never change the ground rules, the data access or the citation rules.\n"
            + "\n".join(lines))


def focus_of(p: Preferences, items: list[dict]) -> dict | None:
    """The default focus (Settings > Answers), when it applies: a user whose scope has several items, who picked one."""
    if not p.focus_scope or len(items) < 2:
        return None
    it = next((x for x in items if x["id"] == p.focus_scope), None)
    if not it:
        return None
    return {"id": it["id"], "label": f"{it['id']} {it['name']}".strip() if it["name"] != it["id"] else it["id"]}


def names_scope(question: str, items: list[dict], wide_terms: str) -> bool:
    """Does the question say which part of the data it is about: any text of any scope item (its id, its name, a
    place or a group name it shares with the others), or a word for the whole scope (`scope_wide_terms`)?
    Then the default focus doesn't apply."""
    q = f" {question.lower()} "
    names = [t.lower() for it in items for t in it.get("terms", [it["id"], it["name"]]) if t]
    terms = [t.strip().lower() for t in (wide_terms or "").split(",") if t.strip()]
    return any(re.search(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", q) for n in names + terms)


def with_focus(question: str, focus: dict | None, items: list[dict], wide_terms: str, unit: str = "items") -> str:
    """The question as the orchestrator model sees it: with the user's default focus made explicit when the question
    names no part of their scope. The saved message is unchanged; the note is visible in the trace."""
    if not focus or names_scope(question, items, wide_terms):
        return question
    return (f"{question}\n\n(Settings note: this question names none of the user's {unit}, so it is about their "
            f"default focus {focus['label']} only. Ask the agents about {focus['id']} and say the answer covers it.)")


def fingerprint(p: Preferences) -> str:
    """What changes the text of an answer. Empty for the defaults, so users who changed nothing share the cache."""
    parts = [p.response_style if p.response_style != "balanced" else "",
             p.number_format if p.number_format != "full" else "",
             p.focus_scope or "", p.custom_instructions]
    if not any(parts):
        return ""
    return hashlib.md5("|".join(parts).encode()).hexdigest()[:12]


# -- storage -----------------------------------------------------------------------------------------------------
class PreferenceRepository:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    @staticmethod
    async def _account_of(conn, user_id: str) -> str:
        r = await (await conn.execute("SELECT COALESCE(account_user_id, user_id)::text AS a FROM app.users "
                                      "WHERE user_id = %s", (user_id,))).fetchone()
        if not r:
            raise LookupError("unknown user")
        return r["a"]

    async def get(self, user_id: str) -> Preferences:
        """The settings in effect for a user (workspace or seeded user): the account's, plus the workspace's focus."""
        async with self.pool.connection() as conn:
            account = await self._account_of(conn, user_id)
            a = await (await conn.execute(f"SELECT {', '.join(ACCOUNT_FIELDS)} FROM app.user_preferences "
                                          "WHERE user_id = %s", (account,))).fetchone()
            w = await (await conn.execute("SELECT focus_scope FROM app.user_preferences WHERE user_id = %s",
                                          (user_id,))).fetchone()
        data = {k: v for k, v in dict(a or {}).items() if v is not None}
        if w and w["focus_scope"]:
            data["focus_scope"] = w["focus_scope"]
        if "tts_speed" in data:
            data["tts_speed"] = float(data["tts_speed"])
        return Preferences.model_validate(data)

    async def update(self, user_id: str, patch: dict) -> Preferences:
        async with self.pool.connection() as conn:
            account = await self._account_of(conn, user_id)
            for row, fields in ((account, ACCOUNT_FIELDS), (user_id, WORKSPACE_FIELDS)):
                changes = {k: v for k, v in patch.items() if k in fields}
                if not changes:
                    continue
                await conn.execute("INSERT INTO app.user_preferences (user_id) VALUES (%s) ON CONFLICT DO NOTHING",
                                   (row,))
                sets = ", ".join(f"{k} = %({k})s" for k in changes)
                await conn.execute(f"UPDATE app.user_preferences SET {sets} WHERE user_id = %(uid)s",
                                   {**changes, "uid": row})
        return await self.get(user_id)

    async def account_users(self, user_id: str) -> list[str]:
        """Every user id that shares this person's account settings (the account and all its workspaces)."""
        async with self.pool.connection() as conn:
            account = await self._account_of(conn, user_id)
            rows = await (await conn.execute(
                "SELECT user_id::text FROM app.users WHERE user_id = %s OR account_user_id = %s",
                (account, account))).fetchall()
        return [r["user_id"] for r in rows]
