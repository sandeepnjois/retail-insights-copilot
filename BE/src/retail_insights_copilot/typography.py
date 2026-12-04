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


def no_em_dash(text: str) -> str:
    """An em dash, with any spaces around it, becomes ' - ' (written \\u2014 here so this file has none)."""
    return _DASH.sub(" - ", text) if EM_DASH in text else text


def scrub(value: Any) -> Any:
    """`no_em_dash` over every string in a JSON-like value (dicts, lists, tuples); other values unchanged."""
    if isinstance(value, str):
        return no_em_dash(value)
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(scrub(v) for v in value)
    return value
