"""Composition root: reads config/infrastructure.yaml and builds the adapter behind each port.

    config/infrastructure.yaml        which adapter serves each port, and its options
          │   ${VAR} / ${VAR:-default} are read from the environment (.env), so secrets stay out of the file
          ▼
    Infrastructure  (one per process) imports and constructs each adapter on first use
          │
          ▼
    core code:   infra().llm.complete(...)   infra().analytics.query(...)   infra().cache.get(...)

This is the only module that turns adapter names into classes. Core code depends on the ports
(retail_insights_copilot.ports) and never imports retail_insights_copilot.adapters - tests/test_architecture.py
fails the build if it does.

Choosing an adapter:
    adapter: redis                         a built-in adapter (adapters/__init__.py lists them)
    adapter: acme_adapters.snowflake:Store  any class implementing the port, from an installed package - so a
                                           deployment can add an adapter without changing this repository
Which file: INFRASTRUCTURE_FILE (absolute, or relative to the repo root), default config/infrastructure.yaml.

Check a configuration (imports every adapter, then pings what can be pinged; secrets masked):
    uv run python -m retail_insights_copilot.infrastructure [--ping]        (make infra-check)
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
import re
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from retail_insights_copilot.config import REPO_ROOT
from retail_insights_copilot.ports.analytics import AnalyticsStore
from retail_insights_copilot.ports.cache import Cache
from retail_insights_copilot.ports.embeddings import EmbeddingProvider
from retail_insights_copilot.ports.identity import IdentityProvider
from retail_insights_copilot.ports.knowledge import KnowledgeBase
from retail_insights_copilot.ports.llm import LLMProvider
from retail_insights_copilot.ports.object_store import ObjectStore
from retail_insights_copilot.ports.prompts import PromptStore
from retail_insights_copilot.ports.speech import SpeechProvider
from retail_insights_copilot.ports.tracing import Tracer

if TYPE_CHECKING:
    from psycopg_pool import AsyncConnectionPool

log = logging.getLogger("infrastructure")

DEFAULT_FILE = REPO_ROOT / "config" / "infrastructure.yaml"

#: yaml key -> the port its adapter must implement
PORTS: dict[str, type] = {
    "llm": LLMProvider,
    "embeddings": EmbeddingProvider,
    "speech": SpeechProvider,
    "analytics_store": AnalyticsStore,
    "knowledge_base": KnowledgeBase,
    "object_store": ObjectStore,
    "cache": Cache,
    "tracing": Tracer,
    "prompt_store": PromptStore,
    "identity": IdentityProvider,
}
APP_DATABASE = "app_database"          # the product's own database (see the yaml): Postgres in this release
_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?-)([^}]*))?\}")
_SECRET = re.compile(r"password|secret|api_key|token|credential", re.I)
_URL_PASSWORD = re.compile(r"(://[^:/@\s]*:)[^@\s]+@")


class InfrastructureError(RuntimeError):
    """The infrastructure configuration is wrong (unknown port or adapter, bad options)."""


def _env(m: re.Match) -> str:
    value, op, default = os.environ.get(m.group(1)), m.group(2), m.group(3) or ""
    if op == ":-":                     # ${VAR:-default}: default when unset or empty
        return value or default
    if op == "-":                      # ${VAR-default}: default only when unset (VAR= keeps it empty)
        return default if value is None else value
    return value or ""                 # ${VAR}


def interpolate(value: Any) -> Any:
    """Replace ${VAR}, ${VAR:-default} and ${VAR-default} in every string, with shell rules. Values stay strings:
    adapters convert types themselves."""
    if isinstance(value, str):
        return _ENV.sub(_env, value)
    if isinstance(value, dict):
        return {k: interpolate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [interpolate(v) for v in value]
    return value


@dataclass(frozen=True)
class PortConfig:
    port: str
    adapter: str
    options: dict[str, Any]


@dataclass(frozen=True)
class InfrastructureConfig:
    path: Path
    ports: dict[str, PortConfig]
    app_database: dict[str, Any]

    def port(self, name: str) -> PortConfig:
        if name not in self.ports:
            raise InfrastructureError(f"No '{name}' section in {self.path}. Add one (see config/infrastructure.yaml).")
        return self.ports[name]


def config_path() -> Path:
    p = Path(os.getenv("INFRASTRUCTURE_FILE") or DEFAULT_FILE)
    return p if p.is_absolute() else REPO_ROOT / p


def load_config(path: Path | None = None) -> InfrastructureConfig:
    path = path or config_path()
    if not path.exists():
        raise InfrastructureError(f"Infrastructure file not found: {path} (set INFRASTRUCTURE_FILE)")
    raw = yaml.safe_load(path.read_text()) or {}
    if unknown := sorted(set(raw) - set(PORTS) - {APP_DATABASE, "version"}):
        raise InfrastructureError(f"{path}: unknown section(s) {', '.join(unknown)}. Ports: {', '.join(PORTS)}")
    ports: dict[str, PortConfig] = {}
    for name in PORTS:
        section = raw.get(name)
        if section is None:
            continue
        if not isinstance(section, dict) or not isinstance(section.get("adapter"), str):
            raise InfrastructureError(f"{path}: '{name}' needs `adapter: <name>` (and optional `options:`).")
        if extra := sorted(set(section) - {"adapter", "options"}):
            raise InfrastructureError(f"{path}: '{name}' has unknown key(s) {', '.join(extra)}; put settings under options.")
        adapter = interpolate(section["adapter"]).strip()
        ports[name] = PortConfig(name, adapter, interpolate(section.get("options") or {}))
    app_db = raw.get(APP_DATABASE) or {}
    if app_db and interpolate(app_db.get("adapter", "postgres")) != "postgres":
        raise InfrastructureError(f"{path}: app_database supports only `adapter: postgres` in this release "
                                  "(the app repositories are written for Postgres; see ROADMAP theme 12).")
    return InfrastructureConfig(path, ports, interpolate(app_db.get("options") or {}))


def adapter_class(port: str, name: str) -> type:
    """The class for adapter `name` of `port`: a built-in name, or 'package.module:Class'."""
    from retail_insights_copilot.adapters import BUILTIN      # a catalog of import paths: nothing is imported yet

    if port not in PORTS:
        raise InfrastructureError(f"Unknown port '{port}'. Ports: {', '.join(PORTS)}")
    target = BUILTIN.get(port, {}).get(name) or (name if ":" in name else None)
    if not target:
        known = ", ".join(BUILTIN.get(port, {})) or "none"
        raise InfrastructureError(f"Unknown {port} adapter '{name}'. Built-in: {known}; or 'package.module:Class'.")
    module, _, attr = target.partition(":")
    try:
        cls = getattr(importlib.import_module(module), attr)
    except (ImportError, AttributeError) as e:
        raise InfrastructureError(f"{port} adapter '{name}': cannot import {target} ({e})") from e
    if not (isinstance(cls, type) and issubclass(cls, PORTS[port])):
        raise InfrastructureError(f"{port} adapter '{name}' ({target}) must subclass "
                                  f"{PORTS[port].__module__}.{PORTS[port].__name__}")
    return cls


class Infrastructure:
    """The adapters of one process. Each is built on first use (construction must not do I/O: adapters connect
    lazily), so a service only needs the infrastructure it actually touches."""

    def __init__(self, config: InfrastructureConfig):
        self.config = config
        self.service = "retail-insights-copilot"
        self._adapters: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._app_db: AsyncConnectionPool | None = None
        self._app_db_lock: asyncio.Lock | None = None

    # -- lifecycle ------------------------------------------------------------------------------------------------
    def start(self, service: str) -> None:
        """Once per process, at startup: names the process (traces, database application_name), starts tracing."""
        self.service = service
        self.tracer.start(service)

    async def aclose(self) -> None:
        for name, adapter in list(self._adapters.items()):
            try:
                await adapter.aclose()
            except Exception as e:  # noqa: BLE001 - shutting down; keep closing the rest
                log.warning("closing %s adapter failed: %s", name, e)
        if self._app_db is not None:
            await self._app_db.close()
            self._app_db = None

    # -- adapters -------------------------------------------------------------------------------------------------
    def get(self, port: str) -> Any:
        adapter = self._adapters.get(port)
        if adapter is not None:
            return adapter
        with self._lock:
            if port not in self._adapters:
                cfg = self.config.port(port)
                cls = adapter_class(port, cfg.adapter)
                try:
                    self._adapters[port] = cls(**cfg.options)
                except TypeError as e:      # unknown or missing option names
                    raise InfrastructureError(f"{port} adapter '{cfg.adapter}': bad options ({e})") from e
                log.info("%s -> %s", port, cfg.adapter)
            return self._adapters[port]

    def override(self, port: str, adapter: Any) -> None:
        """Use this adapter instance for `port` (tests, embedding the core in another host)."""
        if port not in PORTS:
            raise InfrastructureError(f"Unknown port '{port}'")
        if not isinstance(adapter, PORTS[port]):
            raise InfrastructureError(f"{type(adapter).__name__} does not implement {PORTS[port].__name__}")
        with self._lock:
            self._adapters[port] = adapter

    def describe(self) -> dict[str, str]:
        """{port: adapter name} as configured (health endpoint)."""
        return {p: c.adapter for p, c in self.config.ports.items()}

    @property
    def llm(self) -> LLMProvider:
        return self.get("llm")

    @property
    def embeddings(self) -> EmbeddingProvider:
        return self.get("embeddings")

    @property
    def speech(self) -> SpeechProvider:
        return self.get("speech")

    @property
    def analytics(self) -> AnalyticsStore:
        return self.get("analytics_store")

    @property
    def knowledge(self) -> KnowledgeBase:
        return self.get("knowledge_base")

    @property
    def objects(self) -> ObjectStore:
        return self.get("object_store")

    @property
    def cache(self) -> Cache:
        return self.get("cache")

    @property
    def tracer(self) -> Tracer:
        return self.get("tracing")

    @property
    def prompts(self) -> PromptStore:
        return self.get("prompt_store")

    @property
    def identity(self) -> IdentityProvider:
        return self.get("identity")

    # -- the app database -----------------------------------------------------------------------------------------
    async def app_db(self) -> AsyncConnectionPool:
        """The shared pool on the product's own database (users, chats, KPI definitions, audit). Opened on first use.
        The app repositories take this pool; they are written for Postgres in this release."""
        if self._app_db is not None:
            return self._app_db
        if self._app_db_lock is None:
            self._app_db_lock = asyncio.Lock()
        async with self._app_db_lock:
            if self._app_db is None:
                from retail_insights_copilot.db import open_pool

                self._app_db = await open_pool("admin", f"ric-{self.service}",
                                               max_size=int(self.config.app_database.get("pool_max_size") or 10))
        return self._app_db


_infra: Infrastructure | None = None
_infra_lock = threading.Lock()


def infra() -> Infrastructure:
    """This process's infrastructure (built from the configuration file on first call)."""
    global _infra
    if _infra is None:
        with _infra_lock:
            if _infra is None:
                _infra = Infrastructure(load_config())
    return _infra


def set_infra(instance: Infrastructure | None) -> None:
    """Replace (or with None, reset) this process's infrastructure. Tests use it."""
    global _infra
    with _infra_lock:
        _infra = instance


@lru_cache
def config() -> InfrastructureConfig:
    return infra().config


# -- `python -m retail_insights_copilot.infrastructure` ------------------------------------------------------------
def _masked(options: dict) -> dict:
    def mask(k: str, v: Any) -> Any:
        if v and _SECRET.search(k):
            return "****"
        return _URL_PASSWORD.sub(r"\1****@", v) if isinstance(v, str) else v
    return {k: mask(k, v) for k, v in options.items()}


async def check(ping: bool = False) -> bool:
    cfg = load_config()
    inf = Infrastructure(cfg)
    print(f"Infrastructure: {cfg.path}\n")
    ok = True
    for port in PORTS:
        if port not in cfg.ports:
            print(f"  {port:<16} (not configured)")
            continue
        c = cfg.ports[port]
        try:
            adapter = inf.get(port)
            status = "ok"
            if ping and hasattr(adapter, "ping"):
                status = "reachable" if await adapter.ping() else "UNREACHABLE"
                ok &= status == "reachable"
        except Exception as e:  # noqa: BLE001
            status, ok = f"ERROR: {e}", False
        print(f"  {port:<16} {c.adapter:<20} {status}")
        if c.options:
            print(f"  {'':<16} {_masked(c.options)}")
    print(f"\n  {'app_database':<16} {'postgres':<20} {_masked(cfg.app_database)}")
    await inf.aclose()
    return ok


def main() -> None:
    import sys

    logging.basicConfig(level=logging.WARNING)
    sys.exit(0 if asyncio.run(check(ping="--ping" in sys.argv)) else 1)


if __name__ == "__main__":
    main()
