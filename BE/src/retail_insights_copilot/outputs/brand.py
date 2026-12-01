"""Brand: how generated files look. Comes from the use-case profile (`outputs.brand` in data/usecase.yaml), so a
client's colours, font, logo and Office templates apply without code changes. Defaults match the app's theme."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from retail_insights_copilot.config import REPO_ROOT
from retail_insights_copilot.prompts.usecase import usecase

# The app's validated dataviz palette (FE chartTheme.ts, light)
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]


@dataclass(frozen=True)
class Brand:
    name: str = ""
    primary: str = "#1f3a5f"          # headings, title bars
    accent: str = "#257de0"           # rules, highlights
    ink: str = "#1d1d1b"
    muted: str = "#6f6c65"
    surface: str = "#f6f5f2"          # tile / table header background
    good: str = "#00875a"
    warn: str = "#b7791f"
    bad: str = "#c0392b"
    font: str = "Arial"               # Office documents (a font every viewer has)
    series: tuple[str, ...] = field(default_factory=lambda: tuple(SERIES))
    logo: Path | None = None
    pptx_template: Path | None = None
    docx_template: Path | None = None

    def tone(self, status: str) -> str:
        return {"good": self.good, "warn": self.warn, "bad": self.bad}.get(status, self.primary)


def _path(v) -> Path | None:
    if not v:
        return None
    p = Path(v)
    p = p if p.is_absolute() else REPO_ROOT / p
    return p if p.exists() else None


@lru_cache
def brand() -> Brand:
    uc = usecase()
    raw = (uc.raw.get("outputs") or {}).get("brand") or {}
    ctx = uc.raw.get("context") or {}
    defaults = Brand()
    kw = {k: str(raw[k]) for k in ("primary", "accent", "ink", "muted", "surface", "good", "warn", "bad", "font")
          if raw.get(k)}
    return Brand(name=str(raw.get("name") or ctx.get("organization_name") or ctx.get("assistant_name") or ""),
                 series=tuple(raw.get("series") or defaults.series), logo=_path(raw.get("logo")),
                 pptx_template=_path(raw.get("pptx_template")), docx_template=_path(raw.get("docx_template")), **kw)


def rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
