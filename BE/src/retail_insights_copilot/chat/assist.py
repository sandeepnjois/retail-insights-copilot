"""Typing assistance for the chat composer.

  follow_ups()   after each answer: 1-3 next questions the user is likely to ask, grounded in what this
                 assistant can actually answer (the persona's data, SOPs, the chat's files). Saved on the
                 assistant message (metadata.suggestions) and streamed as a `suggestions` SSE event.
  vocabulary()   terms and past questions for inline completion while typing. The browser completes
                 locally (no LLM call per keystroke): words / multi-word terms from the user's domain
                 (KPIs, stores, products, SOPs, their files) and whole questions from their history.
"""

from __future__ import annotations

import json
import logging
import re

from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.chat.repository import DATA_PERIOD, SUGGESTIONS
from retail_insights_copilot.config import settings
from retail_insights_copilot.llm import async_openai_client

log = logging.getLogger("chat.assist")
MAX_SUGGESTION_CHARS = 110

FOLLOW_UP_PROMPT = """You suggest the next questions a {persona} is most likely to ask a retail analytics assistant,
right after the answer below. Write 1 to 3 questions in the user's own voice (first person, e.g. "my store"),
each under 90 characters, specific to what was just discussed (name the store, KPI, category, week or file).

The assistant can answer only from: {scope} data for {period} (sales vs plan, traffic, conversion, ATV/UPT,
inventory and out-of-stocks, labor, margin, shrink, employees), the organisation's SOPs ({sops}){files}.
Do NOT suggest questions about other districts, competitors, forecasts or periods outside that data.
Only name an SOP id if that exact id appears in the answer; otherwise say "the SOP" (ids are easy to mix up).
Good follow-ups dig into a driver, compare with a benchmark or week, ask what the SOP requires next, or
turn the finding into an action. Don't repeat the question that was just asked. Fewer, better questions are
fine; if nothing useful follows (e.g. a greeting), return an empty list.

Return JSON only: {{"questions": ["...", "..."]}}"""


def _clean(q: str) -> str:
    q = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", str(q)).strip().strip('"').strip()
    q = re.sub(r"\s+", " ", q)
    if q and q[-1] not in "?.!":
        q += "?"
    return q[:MAX_SUGGESTION_CHARS]


def parse_questions(raw: str) -> list[str]:
    """Tolerant: JSON object, JSON list, or one question per line."""
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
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


async def follow_ups(*, persona: str, stores: list[str], question: str, answer: str, documents: list[dict],
                     sops: list[str]) -> list[str]:
    scope = f"store {stores[0]}" if len(stores) == 1 else f"stores {', '.join(stores)}"
    files = (f", and the files the user attached to this chat: {', '.join(d['filename'] for d in documents)}"
             if documents else "")
    system = FOLLOW_UP_PROMPT.format(persona=persona.replace("_", " "), scope=scope, period=DATA_PERIOD,
                                     sops=", ".join(sops) or "none", files=files)
    try:
        r = await async_openai_client().chat.completions.create(
            model=settings().suggest_model, max_tokens=220, temperature=0.3,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": f"Question: {question}\n\nAnswer:\n{answer[:3000]}"}])
        qs = parse_questions(r.choices[0].message.content or "")
    except Exception as e:  # noqa: BLE001 - suggestions are optional
        log.warning("follow-up suggestions failed: %s", e)
        return []
    asked = question.strip().lower().rstrip("?")
    return [q for q in qs if q.lower().rstrip("?") != asked]


# -- vocabulary for inline completion --------------------------------------------------------------------
METRICS = [
    "net sales", "sales vs plan", "percent of plan", "conversion rate", "foot traffic", "transactions",
    "average transaction value", "units per transaction", "out-of-stock rate", "in-stock", "inventory",
    "on-hand units", "weeks of supply", "replenishment", "sales per labor hour", "labor hours", "labor cost",
    "overtime", "scheduling", "gross margin", "markdown", "discount rate", "price match", "service recovery",
    "shrink", "loss prevention", "high-theft", "employee turnover", "headcount", "open positions",
    "fiscal week", "fiscal month", "last quarter", "this quarter", "week over week", "versus plan",
    "root cause", "year to date", "district average", "benchmark", "escalation", "corrective action",
]
GENERIC = [
    "compare", "comparison", "performance", "performing", "trend", "breakdown", "by category", "by week",
    "by store", "which", "worst", "best", "highest", "lowest", "biggest", "drivers", "driven", "explain",
    "summarise", "summarize", "summary", "recommend", "recommendations", "actions", "should", "required",
    "requirement", "standard", "threshold", "target", "attention", "improve", "improvement", "impact",
    "happened", "category", "categories", "products", "product", "vendor", "vendors", "September", "October",
    "August", "quarter", "attached", "spreadsheet", "document", "presentation", "report",
]


async def vocabulary(pool: AsyncConnectionPool, user: dict, persona: str, uploads: list[dict]) -> dict:
    terms: dict[str, tuple[str, int, str]] = {}           # lower -> (text, weight, kind)

    def add(text: str | None, weight: int, kind: str) -> None:
        text = " ".join(str(text or "").split())
        if len(text) < 3 or len(text) > 80:
            return
        k = text.lower()
        if k not in terms or terms[k][1] < weight:
            terms[k] = (text, weight, kind)

    for s in user.get("stores", []):
        add(s["store_id"], 8, "store")
        add(s["store_name"], 7, "store")
        add(s.get("city"), 5, "store")
    async with pool.connection() as conn:
        kpis = await (await conn.execute("""
            SELECT DISTINCT d.kpi_code, d.kpi_name FROM app.user_kpis uk JOIN app.kpi_definitions d USING (kpi_id)
            JOIN app.personas p ON p.persona_id = uk.persona_id
            WHERE uk.user_id = %s AND p.persona_code = %s AND uk.is_visible""",
            (user["user_id"], persona))).fetchall()
        products = await (await conn.execute(
            "SELECT DISTINCT product_name, category, subcategory, brand, vendor_name FROM tenant.dim_product")).fetchall()
        sops = await (await conn.execute("""
            SELECT d.sop_id, d.title, array_agg(DISTINCT c.section_title) AS sections
            FROM tenant.sop_documents d JOIN tenant.sop_chunks c USING (sop_id)
            WHERE %s = ANY(d.readable_by) GROUP BY d.sop_id, d.title""", (persona,))).fetchall()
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
    for p in products:
        add(p["category"], 7, "category")
        add(p["subcategory"], 5, "category")
        add(p["product_name"], 5, "product")
        add(p["brand"], 4, "product")
        add(p["vendor_name"], 4, "vendor")
    for s in sops:
        add(s["sop_id"], 7, "sop")
        add(s["title"], 5, "sop")
        for t in s["sections"] or []:
            add(t, 3, "sop")
    for u in uploads:
        add(u["filename"], 6, "file")
    for m in METRICS:
        add(m, 6, "metric")
    for g in GENERIC:
        add(g, 2, "word")
    questions = list(dict.fromkeys([*SUGGESTIONS.get(persona, []), *(r["q"] for r in offered),
                                    *(" ".join(r["q"].split()) for r in history)]))
    ranked = sorted(terms.values(), key=lambda t: (-t[1], len(t[0])))
    return {"terms": [{"text": t, "weight": w, "kind": k} for t, w, k in ranked], "questions": questions[:300]}
