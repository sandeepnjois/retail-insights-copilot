"""Prompt registry: every agent's system prompt is a versioned template in a prompt store.

    prompt store (MLflow Prompt Registry today)   prompts:/copilot.data_analyst@production  ← edited / versioned /
        │                                          promoted in the store's UI
        │  (cached per process for PROMPT_CACHE_SECONDS, default 60s)
        ▼
    Prompt.render(variables)     {{variable}} placeholders filled from the session context (see session.py) plus
                                 per-call values (today, the preloaded schema, ...)

Templates are generic: nothing about a client, an industry or a persona is written into them. Everything
use-case specific arrives as a variable, so one set of prompts serves any use case, and a business user can
tune the wording without a deploy.

Names are `<PROMPT_NAMESPACE>.<prompt>` (default namespace `copilot`), resolved through the alias in
PROMPT_ALIAS (default `production`). The store is an adapter (ports/prompts.py; `prompt_store:` in
config/infrastructure.yaml). With MLflow: save a new version in the MLflow UI, then move the `production` alias to
it; PROMPT_ALIAS=latest serves every new version as soon as it is saved.

Fallback: the generic defaults in `prompts/templates/*.md` (the same text `make prompts` registers). They
are used when the store is unreachable or a prompt hasn't been registered yet, so the app never stops answering
because of the registry; the trace records `source: bundled` when that happens. If the store fails after a
prompt was loaded, the last version fetched keeps being served.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from retail_insights_copilot.config import settings
from retail_insights_copilot.ports.prompts import PromptStore

log = logging.getLogger("prompts")

TEMPLATES_DIR = Path(__file__).parent / "templates"
_VAR = re.compile(r"\{\{\s*([A-Za-z_][\w]*)\s*\}\}")
_RETRY_AFTER_SECONDS = 30          # a prompt the store didn't have is asked for again after this long
_reported_missing: set[tuple[str, str, str]] = set()


def bundled_names() -> list[str]:
    return sorted(p.stem for p in TEMPLATES_DIR.glob("*.md"))


def bundled_template(name: str) -> str:
    return (TEMPLATES_DIR / f"{name}.md").read_text()


def variables_of(template: str) -> list[str]:
    return list(dict.fromkeys(_VAR.findall(template)))


def render(template: str, variables: dict[str, Any]) -> tuple[str, list[str]]:
    """Fill {{name}} placeholders. Unknown names become empty (and are reported) so a template edited in
    MLflow with a typo degrades instead of failing the turn. Runs of blank lines left by empty values are
    collapsed."""
    missing: list[str] = []

    def sub(m: re.Match) -> str:
        v = variables.get(m.group(1))
        if v is None:
            missing.append(m.group(1))
            return ""
        return str(v).strip() if isinstance(v, str) else str(v)

    text = _VAR.sub(sub, template)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip(), list(dict.fromkeys(missing))


@dataclass(frozen=True)
class Prompt:
    name: str                 # logical name: data_analyst
    full_name: str            # registry name: copilot.data_analyst
    template: str
    version: str              # the store's version id, or "bundled"
    source: str               # the store (e.g. mlflow) | bundled
    alias: str = ""

    @property
    def ref(self) -> dict:
        """What traces and message metadata record about the prompt used."""
        return {"name": self.full_name, "version": self.version, "source": self.source}

    def render(self, variables: dict[str, Any]) -> str:
        text, missing = render(self.template, variables)
        new = [m for m in missing if (self.full_name, self.version, m) not in _reported_missing]
        if new:   # once per prompt version: an optional slot the use case leaves out is normal
            _reported_missing.update((self.full_name, self.version, m) for m in new)
            log.info("prompt %s v%s: no value for {{%s}} (rendered empty)", self.full_name, self.version,
                     "}}, {{".join(new))
        return text


@dataclass
class PromptRegistry:
    store: PromptStore
    namespace: str = "copilot"
    alias: str = "production"
    cache_seconds: float = 60
    _cache: dict[str, tuple[float, Prompt]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def full_name(self, name: str) -> str:
        return f"{self.namespace}.{name}" if self.namespace else name

    # -- reading -------------------------------------------------------------------------------
    def get(self, name: str) -> Prompt:
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(name)
        if hit and hit[0] > now:
            return hit[1]
        fresh = self._fetch(name)
        if fresh is None:                                   # store down or prompt not registered
            stale = hit[1] if hit and hit[1].source != "bundled" else None
            fresh = stale or self._bundled(name)
            ttl = self.cache_seconds if stale else min(self.cache_seconds, _RETRY_AFTER_SECONDS)
        else:
            ttl = self.cache_seconds
        with self._lock:
            self._cache[name] = (now + ttl, fresh)
        return fresh

    async def aget(self, name: str) -> Prompt:
        """Async callers: a cache hit is instant; a refresh runs the (blocking) store client in a thread."""
        hit = self._cache.get(name)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        return await asyncio.to_thread(self.get, name)

    def invalidate(self, name: str | None = None) -> None:
        with self._lock:
            if name:
                self._cache.pop(name, None)
            else:
                self._cache.clear()

    def _bundled(self, name: str) -> Prompt:
        return Prompt(name=name, full_name=self.full_name(name), template=bundled_template(name),
                      version="bundled", source="bundled")

    def _fetch(self, name: str) -> Prompt | None:
        full = self.full_name(name)
        try:
            stored = self.store.get(full, self.alias)
        except Exception as e:  # noqa: BLE001 - the contract says stores never raise; don't trust it with a turn
            log.warning("prompt store failed for %s@%s: %s", full, self.alias, e)
            stored = None
        if stored is None:
            return None
        return Prompt(name=name, full_name=full, template=stored.template, version=stored.version,
                      source=self.store.source, alias=self.alias)


@lru_cache
def registry() -> PromptRegistry:
    from retail_insights_copilot.infrastructure import infra

    s = settings()
    return PromptRegistry(store=infra().prompts, namespace=s.prompt_namespace, alias=s.prompt_alias,
                          cache_seconds=s.prompt_cache_seconds)
