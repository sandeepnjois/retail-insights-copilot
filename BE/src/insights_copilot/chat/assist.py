"""Typing assistance for the chat composer.

  follow_ups()   after a substantive answer (one built from data, knowledge documents or files; the caller decides): 0-3 next
                 questions that move the user's own line of inquiry forward (it sees their earlier questions),
                 grounded in what this assistant can actually answer (the persona's data, knowledge sources,
                 the chat's files).
                 Prompt: `<namespace>.follow_ups` (registry), filled from the session context. Saved on the
                 assistant message (metadata.suggestions) and streamed as a `suggestions` SSE event.
  vocabulary()   terms and past questions for inline completion while typing. The browser completes
                 locally (no LLM call per keystroke): words / multi-word terms from the user's domain
                 (KPIs, their scope units, tenant values named in the use-case profile, knowledge documents, their files,
                 the profile's vocabulary) and whole
                 questions (the persona's starter questions and the user's history).
"""

from __future__ import annotations

import json
import logging
import re

from psycopg_pool import AsyncConnectionPool

from insights_copilot import observability as obs
from insights_copilot.config import settings
from insights_copilot.llm import async_openai_client
from insights_copilot.prompts.registry import registry
from insights_copilot.prompts.session import prompt_vars
from insights_copilot.usecase import usecase

log = logging.getLogger("chat.assist")
MAX_SUGGESTION_CHARS = 110

def _clean(q: str) -> str:
    q = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", str(q)).strip().strip('"').strip()
    q = re.sub(r"\s+", " ", q)
    if q and q[-1] not in "?.!":
        q += "?"
    return q[:MAX_SUGGESTION_CHARS]


def parse_questions(raw: str) -> list[str]:
    """Tolerant: JSON object, JSON list, or one question per line."""
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    items: list = []
    try:
        data = json.loads(raw)
        items = data.get("questions", []) if isinstance(data, dict) else data if isinstance(data, list) else []
    except ValueError:
        items = [line for line in raw.splitlines() if line.strip().endswith("?")]
    out, seen = [], set()
    for q in items:
        q = _clean(q)
        if len(q) > 8 and q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out[:3]


async def follow_ups(*, session: dict, question: str, answer: str, documents: list[dict],
                     earlier: list[str] = (), on_usage=None) -> tuple[list[str], dict | None]:
    """(questions, prompt ref). `session` is the user's session context; `earlier` the user's previous questions
    in this chat, oldest first. `on_usage(model, input_tokens, output_tokens)` is awaited with the call's token
    usage (daily credits)."""
    files = (f", and the files the user attached to this chat: {', '.join(d['filename'] for d in documents)}"
             if documents else "")
    thread = ("Earlier questions in this chat (oldest first):\n" + "\n".join(f"- {q[:200]}" for q in earlier) + "\n\n"
              if earlier else "")
    try:
        prompt = await registry().aget("follow_ups")
        system = prompt.render(prompt_vars(session, "follow_ups", files_note=files))
        r = await obs.acomplete(
            # No response_format: JSON mode is OpenAI-only (Anthropic models behind the gateway reject it), and
            # parse_questions accepts JSON, fenced JSON or one question per line.
            async_openai_client(), "Follow-ups", model=settings().suggest_model, max_tokens=220, temperature=0.3,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": thread + f"Question: {question}\n\nAnswer:\n{answer[:3000]}"}])
        if on_usage and (u := getattr(r, "usage", None)):
            await on_usage(settings().suggest_model, u.prompt_tokens or 0, u.completion_tokens or 0)
        qs = parse_questions(r.choices[0].message.content or "")
    except Exception as e:  # noqa: BLE001 - suggestions are optional
        log.warning("follow-up suggestions failed: %s", e)
        return [], None
    asked = question.strip().lower().rstrip("?")
    return [q for q in qs if q.lower().rstrip("?") != asked], prompt.ref


# -- vocabulary for inline completion --------------------------------------------------------------------
async def vocabulary(pool: AsyncConnectionPool, user: dict, persona: str, uploads: list[dict],
                     starter_questions: list[str]) -> dict:
    terms: dict[str, tuple[str, int, str]] = {}           # lower -> (text, weight, kind)

    def add(text: str | None, weight: int, kind: str) -> None:
        text = " ".join(str(text or "").split())
        if len(text) < 3 or len(text) > 80:
            return
        k = text.lower()
        if k not in terms or terms[k][1] < weight:
            terms[k] = (text, weight, kind)

    uc = usecase()
    for s in user.get("scope", []):
        add(s["id"], 8, "scope")
        add(s["name"], 7, "scope")
        for v in (s.get("attrs") or {}).values():
            add(v if isinstance(v, str) else None, 5, "scope")
    async with pool.connection() as conn:
        kpis = await (await conn.execute("""
            SELECT DISTINCT d.kpi_code, d.kpi_name FROM app.user_kpis uk JOIN app.kpi_definitions d USING (kpi_id)
            JOIN app.personas p ON p.persona_id = uk.persona_id
            WHERE uk.user_id = %s AND p.persona_code = %s AND uk.is_visible""",
            (user["user_id"], persona))).fetchall()
        values = []
        for src in uc.vocabulary_sources:
            cols = ", ".join(src["columns"])
            rows = await (await conn.execute(f"SELECT DISTINCT {cols} FROM tenant.{src['table']}")).fetchall()
            values.append((src, rows))
        docs = await (await conn.execute("""
            SELECT d.doc_id, d.title, array_agg(DISTINCT c.section_title) AS sections
            FROM tenant.kb_documents d JOIN tenant.kb_chunks c USING (doc_id)
            WHERE %s = ANY(d.readable_by) GROUP BY d.doc_id, d.title""", (persona,))).fetchall()
        history = await (await conn.execute("""
            SELECT min(b->>'text') AS q, max(m.created_at) AS last_at FROM app.messages m
            JOIN app.conversations c USING (conversation_id), jsonb_array_elements(m.content) b
            WHERE c.user_id = %s AND c.status <> 'deleted' AND m.role = 'user' AND b->>'type' = 'text'
              AND length(b->>'text') BETWEEN 12 AND 200
            GROUP BY lower(b->>'text') ORDER BY last_at DESC LIMIT 200""", (user["user_id"],))).fetchall()
        offered = await (await conn.execute("""
            SELECT jsonb_array_elements_text(m.metadata->'suggestions') AS q FROM app.messages m
            JOIN app.conversations c USING (conversation_id)
            WHERE c.user_id = %s AND c.status <> 'deleted' AND m.role = 'assistant' AND m.metadata ? 'suggestions'
            ORDER BY m.created_at DESC LIMIT 60""", (user["user_id"],))).fetchall()
    for k in kpis:
        add(k["kpi_name"], 9, "kpi")
        add(k["kpi_code"], 6, "kpi")
    for src, rows in values:
        for r in rows:
            for col, weight in src["columns"].items():
                add(r[col] if isinstance(r[col], str) else None, weight, src["kind"])
    for d in docs:
        add(d["doc_id"], 7, "knowledge")
        add(d["title"], 5, "knowledge")
        for t in d["sections"] or []:
            add(t, 3, "knowledge")
    for u in uploads:
        add(u["filename"], 6, "file")
    vocab = uc.vocabulary
    for m in vocab["metrics"]:
        add(m, 6, "metric")
    for g in vocab["words"]:
        add(g, 2, "word")
    questions = list(dict.fromkeys([*starter_questions, *(r["q"] for r in offered),
                                    *(" ".join(r["q"].split()) for r in history)]))
    ranked = sorted(terms.values(), key=lambda t: (-t[1], len(t[0])))
    return {"terms": [{"text": t, "weight": w, "kind": k} for t, w, k in ranked], "questions": questions[:300]}
