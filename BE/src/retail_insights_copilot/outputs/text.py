"""Text helpers shared by the renderers: inline markdown (bold / italic), value formatting, file names."""

from __future__ import annotations

import re
from datetime import date, datetime

_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*\s][^*]*\*)")


def runs(text: str) -> list[tuple[str, bool, bool]]:
    """'Sales hit **98.4%** of *plan*' -> [(text, bold, italic), ...]."""
    out = []
    for part in _INLINE.split(text or ""):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            out.append((part[2:-2], True, False))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append((part[1:-1], False, True))
        else:
            out.append((part, False, False))
    return out


def plain(text: str) -> str:
    return "".join(t for t, _, _ in runs(text))


def fmt(v) -> str:
    """A cell value for reading: thousands separators, at most 2 decimals, dates as written."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        if v.is_integer() and abs(v) >= 1000:
            return f"{v:,.0f}"
        return f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v) < 1000 else f"{v:,.1f}"
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return str(v)


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def safe_filename(title: str, ext: str) -> str:
    base = re.sub(r"[^\w\s.-]", "", title or "output").strip()
    base = re.sub(r"\s+", " ", base)[:80].strip(" .") or "output"
    return f"{base}.{ext}"


def today_label() -> str:
    d = date.today()
    return f"{d.strftime('%B')} {d.day}, {d.year}"
