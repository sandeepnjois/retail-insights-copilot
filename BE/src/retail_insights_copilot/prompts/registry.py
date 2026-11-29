"""Prompt registry: every agent's system prompt is a versioned template in the MLflow Prompt Registry.

    MLflow  prompts:/copilot.data_analyst@production   ← edited / versioned / promoted in the MLflow UI
        │  (cached per process for PROMPT_CACHE_SECONDS, default 60s)
        ▼
    Prompt.render(variables)     {{variable}} placeholders filled from the session context (Redis, see
                                 session.py) plus per-call values (today, the preloaded schema, ...)

Templates are generic: nothing about a client, an industry or a persona is written into them. Everything
use-case specific arrives as a variable, so one set of prompts serves any use case, and a business user can
tune the wording in MLflow without a deploy.

Names are `<PROMPT_NAMESPACE>.<prompt>` (default namespace `copilot`), resolved through the alias in
PROMPT_ALIAS (default `production`). To publish an edit: save a new version in the MLflow UI, then move the
`production` alias to it. Set PROMPT_ALIAS=latest to serve every new version as soon as it is saved.

Fallback: the generic defaults in `prompts/templates/*.md` (the same text `make prompts` registers). They
are used when MLflow is unreachable or a prompt hasn't been registered yet, so the app never stops answering
because of the registry; the trace records `source: bundled` when that happens. If MLflow fails after a
prompt was loaded, the last version fetched keeps being served.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from retail_insights_copilot.config import settings

log = logging.getLogger("prompts")

TEMPLATES_DIR = Path(__file__).parent / "templates"
_VAR = re.compile(r"\{\{\s*([A-Za-z_][\w]*)\s*\}\}")
_RETRY_AFTER_SECONDS = 30          # after MLflow is found down, don't probe it again for this long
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
    version: str              # MLflow version number, or "bundled"
    source: str               # mlflow | bundled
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
    tracking_uri: str
    namespace: str = "copilot"
    alias: str = "production"
    cache_seconds: float = 60
    _cache: dict[str, tuple[float, Prompt]] = field(default_factory=dict)
    _down_until: float = 0.0
    _warned: set[str] = field(default_factory=set)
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
        if fresh is None:                                   # MLflow down or prompt not registered
            stale = hit[1] if hit and hit[1].source == "mlflow" else None
            fresh = stale or self._bundled(name)
            ttl = self.cache_seconds if stale else min(self.cache_seconds, _RETRY_AFTER_SECONDS)
        else:
            ttl = self.cache_seconds
        with self._lock:
            self._cache[name] = (now + ttl, fresh)
        return fresh

    async def aget(self, name: str) -> Prompt:
        """Async callers: a cache hit is instant; a refresh runs the (blocking) MLflow client in a thread."""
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

    def _reachable(self) -> bool:
        if not self.tracking_uri or time.monotonic() < self._down_until:
            return False
        try:   # the MLflow client retries for minutes against a server that is down: probe first
            urllib.request.urlopen(f"{self.tracking_uri.rstrip('/')}/health", timeout=2)
            return True
        except Exception as e:  # noqa: BLE001
            self._down_until = time.monotonic() + _RETRY_AFTER_SECONDS
            log.warning("prompt registry unreachable at %s (%s); serving cached / bundled prompts",
                        self.tracking_uri, e)
            return False

    def _fetch(self, name: str) -> Prompt | None:
        if not self._reachable():
            return None
        full = self.full_name(name)
        try:
            pv = client(self.tracking_uri).load_prompt(f"prompts:/{full}@{self.alias}", allow_missing=True)
        except Exception as e:  # noqa: BLE001 - an alias that doesn't exist raises on some versions
            pv, err = None, e
        else:
            err = None
        if pv is None:
            if full not in self._warned:
                self._warned.add(full)
                log.warning("prompt %s@%s not in the registry (%s); using the bundled default. Run `make prompts`.",
                            full, self.alias, err or "not found")
            return None
        if not isinstance(pv.template, str):
            log.warning("prompt %s v%s is a chat prompt; only text prompts are supported", full, pv.version)
            return None
        return Prompt(name=name, full_name=full, template=pv.template, version=str(pv.version), source="mlflow",
                      alias=self.alias)


@lru_cache
def client(tracking_uri: str):
    from mlflow import MlflowClient

    return MlflowClient(tracking_uri=tracking_uri)


@lru_cache
def registry() -> PromptRegistry:
    s = settings()
    return PromptRegistry(tracking_uri=s.mlflow_tracking_uri, namespace=s.prompt_namespace, alias=s.prompt_alias,
                          cache_seconds=s.prompt_cache_seconds)
