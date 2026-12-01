"""MLflow Prompt Registry: prompts are edited, versioned and promoted (alias) in the MLflow UI.

Names are `<namespace>.<prompt>`, resolved through an alias (prompts:/copilot.data_analyst@production). When the
server is down this store returns None for 30 seconds without trying again (the MLflow client otherwise retries for
minutes), and the core serves its cached or bundled copy.
"""

from __future__ import annotations

import logging
import time
import urllib.request
from functools import cached_property

from retail_insights_copilot.ports.prompts import PromptStore, StoredPrompt

log = logging.getLogger("prompts")
_RETRY_AFTER_SECONDS = 30


class MlflowPromptStore(PromptStore):
    source = "mlflow"

    def __init__(self, tracking_uri: str = "", ui_url: str = ""):
        self.tracking_uri = (tracking_uri or "").rstrip("/")
        self.ui_base = (ui_url or tracking_uri or "").rstrip("/")
        self._down_until = 0.0
        self._warned: set[str] = set()

    @cached_property
    def client(self):
        from mlflow import MlflowClient

        return MlflowClient(tracking_uri=self.tracking_uri)

    def _reachable(self) -> bool:
        if not self.tracking_uri or time.monotonic() < self._down_until:
            return False
        try:   # the MLflow client retries for minutes against a server that is down: probe first
            urllib.request.urlopen(f"{self.tracking_uri}/health", timeout=2)
            return True
        except Exception as e:  # noqa: BLE001
            self._down_until = time.monotonic() + _RETRY_AFTER_SECONDS
            log.warning("prompt registry unreachable at %s (%s); serving cached / bundled prompts", self.tracking_uri, e)
            return False

    def get(self, full_name: str, alias: str) -> StoredPrompt | None:
        if not self._reachable():
            return None
        try:
            pv = self.client.load_prompt(f"prompts:/{full_name}@{alias}", allow_missing=True)
        except Exception as e:  # noqa: BLE001 - an alias that doesn't exist raises on some versions
            pv, err = None, e
        else:
            err = None
        if pv is None:
            if full_name not in self._warned:
                self._warned.add(full_name)
                log.warning("prompt %s@%s not in the registry (%s); using the bundled default. Run `make prompts`.",
                            full_name, alias, err or "not found")
            return None
        if not isinstance(pv.template, str):
            log.warning("prompt %s v%s is a chat prompt; only text prompts are supported", full_name, pv.version)
            return None
        return StoredPrompt(template=pv.template, version=str(pv.version))

    def ui_url(self, full_name: str | None = None) -> str | None:
        if not self.ui_base:
            return None
        return f"{self.ui_base}/#/prompts/{full_name}" if full_name else f"{self.ui_base}/#/prompts"
