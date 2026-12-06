"""House style for text people read: no em dashes, anywhere (answers, titles, activity, generated files).

The prompts ask the model to write without them; this is the guarantee. Everything shown to the user passes
through `no_em_dash` / `scrub`: the SSE stream, saved messages and titles, the conversation window, and the
document models the outputs server renders.
"""

from __future__ import annotations

import re
from typing import Any

EM_DASH = "\u2014"
_DASH = re.compile(r"[ \t]*\u2014[ \t]*")
# An em dash right before a figure ("amber \u2014 0.7 points above"): a hyphen there would read as a minus sign
# ("amber - 0.7"), so it becomes a comma. Figures: digits, a decimal point, or a currency sign or sign before them.
# Between two figures it is a range ("27 \u2014 39") and stays a spaced hyphen.
_DASH_BEFORE_NUMBER = re.compile(r"[ \t]*\u2014[ \t]*(?=[$\u00a3\u20ac+\u2212-]?\.?\d)")


def _before_number(m: re.Match) -> str:
    before = m.string[:m.start()].rstrip()
    return " - " if before[-1:].isdigit() or before[-1:] == "%" else ", "


def no_em_dash(text: str) -> str:
    """An em dash, with any spaces around it, becomes ', ' before a figure and ' - ' elsewhere (written \\u2014
    here so this file has none)."""
    if EM_DASH not in text:
        return text
    return _DASH.sub(" - ", _DASH_BEFORE_NUMBER.sub(_before_number, text))


def scrub(value: Any) -> Any:
    """`no_em_dash` over every string in a JSON-like value (dicts, lists, tuples); other values unchanged."""
    if isinstance(value, str):
        return no_em_dash(value)
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(scrub(v) for v in value)
    return value
