"""The use-case profile (data/usecase.yaml by default, or USECASE_FILE): everything domain-specific the
generic prompts need, kept out of code and out of the prompt templates. See the file's header."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

from retail_insights_copilot.config import REPO_ROOT, settings

DEFAULT_FILE = REPO_ROOT / "data" / "usecase.yaml"


class _Blank(dict):
    def __missing__(self, key: str) -> str:
        return ""


@dataclass(frozen=True)
class UseCase:
    raw: dict
    path: Path

    @property
    def context(self) -> dict[str, str]:
        """Variables every prompt can use."""
        return {k: _text(v) for k, v in (self.raw.get("context") or {}).items()}

    def agent_vars(self, key: str) -> dict[str, str]:
        """Variables for one agent's prompt (the `card` is not a prompt variable)."""
        return {k: _text(v) for k, v in (self.raw.get("agents", {}).get(key) or {}).items() if k != "card"}

    def all_agent_vars(self) -> dict[str, dict[str, str]]:
        return {k: self.agent_vars(k) for k in self.raw.get("agents", {})}

    def card(self, key: str) -> dict:
        return (self.raw.get("agents", {}).get(key) or {}).get("card") or {}

    def scope_label(self, stores: list[dict]) -> str:
        """{{data_scope}}: how this user's data access is described in prompts."""
        if not stores:
            return "no data"
        labels = self.raw.get("scope_labels") or {}
        fields = _Blank({**stores[0], "store_ids": ", ".join(s["store_id"] for s in stores), "count": len(stores)})
        tpl = labels.get("single" if len(stores) == 1 else "multiple") or "{store_ids}"
        return tpl.format_map(fields).strip()

    @property
    def fiscal_year_start(self) -> date | None:
        """First day of fiscal week 1 (`calendar.fiscal_year_start`), so tools can turn fiscal weeks into dates
        in code instead of the model doing date arithmetic. None when the use case has no fiscal calendar."""
        v = (self.raw.get("calendar") or {}).get("fiscal_year_start")
        return v if isinstance(v, date) else date.fromisoformat(str(v)) if v else None

    @property
    def vocabulary(self) -> dict[str, list[str]]:
        v = self.raw.get("vocabulary") or {}
        return {"metrics": list(v.get("metrics") or []), "words": list(v.get("words") or [])}


def _text(v) -> str:
    if isinstance(v, list):
        return "\n".join(f"- {x}" for x in v)
    return "" if v is None else str(v).strip()


@lru_cache
def usecase() -> UseCase:
    path = Path(settings().usecase_file) if settings().usecase_file else DEFAULT_FILE
    if not path.is_absolute():
        path = REPO_ROOT / path
    return UseCase(raw=yaml.safe_load(path.read_text()) or {}, path=path)
