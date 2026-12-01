"""Draft a verified query from a candidate with the LLM: a name, example questions and a parameterised template.

The admin asks for a draft on the review screen; nothing is saved until they approve. The prompt is the generic
registry template `<ns>.verified_query_draft`, filled from the use-case profile. The draft is checked like any
edit (template.check_template), so the admin sees problems before approving.
"""

from __future__ import annotations

import json
import re

from retail_insights_copilot import observability as obs
from retail_insights_copilot.infrastructure import infra
from retail_insights_copilot.llm import complete
from retail_insights_copilot.prompts.registry import registry
from retail_insights_copilot.prompts.usecase import usecase
from retail_insights_copilot.verified.template import PARAM_TYPES, TemplateError, parse_params


def _json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1] if start >= 0 else text)


async def draft(candidate: dict, store_ids: set[str]) -> dict:
    """{name, description, questions, sql_template, parameters, prompt} proposed for this candidate."""
    prompt = await registry().aget("verified_query_draft")
    system = prompt.render({**usecase().context, "parameter_types": ", ".join(PARAM_TYPES)})
    user = (f"Original question: {candidate.get('original_question') or '(not recorded)'}\n\n"
            f"SQL that answered it ({infra().analytics.dialect_label}):\n{candidate['original_sql']}\n\n"
            f"Store ids in this organisation: {', '.join(sorted(store_ids)) or 'unknown'}")
    with obs.span("verified_query_draft", "AGENT", inputs={"query_id": candidate.get("query_id")}):
        obs.link_prompts([prompt.ref], trace=True)
        r = await complete("Verified query draft", [{"role": "system", "content": system},
                                                    {"role": "user", "content": user}],
                           temperature=0, max_tokens=1500, json_mode=True)
    try:
        d = _json(r.text)
    except (ValueError, IndexError) as e:
        raise TemplateError("The draft could not be read; edit the query by hand.") from e
    params = d.get("parameters") if isinstance(d.get("parameters"), list) else []
    try:
        params = [p.to_dict() for p in parse_params(params)]
    except TemplateError:
        params = [p for p in params if isinstance(p, dict)]       # shown as-is; the check reports the problem
    questions = [str(q).strip() for q in d.get("questions") or [] if str(q).strip()][:8]
    return {"name": str(d.get("name") or "")[:160], "description": str(d.get("description") or ""),
            "questions": questions, "sql_template": str(d.get("sql_template") or candidate["sql_template"]),
            "parameters": params, "prompt": prompt.ref}
