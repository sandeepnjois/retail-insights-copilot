"""Where a check gets its numbers and its explanation: the same governed MCP tools the chat agents use, called on
behalf of the rule's owner (trusted headers), so row-level security, the KPI definitions and the driver trees are
exactly those of a chat answer.

    KpiSource.run_kpi    tenant-data MCP `run_kpi`  (governed KPI SQL per unit + rollup, GREEN/AMBER/RED status)
    KpiSource.explain    diagnostics MCP `list_driver_trees` + `diagnose`  (the deterministic driver-tree walk; no LLM)

Tests pass a fake with the same two methods.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Protocol

from langchain_mcp_adapters.client import MultiServerMCPClient

from insights_copilot.config import settings
from insights_copilot.security.scope import internal_headers

log = logging.getLogger("alerts")


class KpiSource(Protocol):
    """Where checks get KPI values and explanations (the port; MCP over the tenant-data and diagnostics servers)."""
    async def run_kpi(self, user_id: str, persona: str, kpi_code: str, start: date, end: date,
                      scope_ids: list[str] | None) -> dict:
        """A governed KPI per unit and the rollup, for a date range, as the owner (narrowed to `scope_ids`)."""

    async def explain(self, user_id: str, persona: str, kpi_code: str, first: int, last: int,
                      scope_ids: list[str] | None) -> dict | None:
        """The driver-tree diagnosis of a KPI over periods `first`-`last` as the owner, or None without a tree."""


def _data(result) -> dict:
    if result.isError:
        text = " ".join(getattr(c, "text", "") for c in result.content or [])
        raise RuntimeError(text or "tool error")
    return result.structuredContent or json.loads(result.content[0].text)


class McpSources:
    """KpiSource over the copilot's MCP servers (tenant-data, diagnostics)."""

    def _client(self, name: str, url: str, user_id: str, persona: str) -> MultiServerMCPClient:
        return MultiServerMCPClient({name: {"transport": "streamable_http", "url": url,
                                            "headers": internal_headers(user_id, persona)}})

    async def run_kpi(self, user_id, persona, kpi_code, start, end, scope_ids) -> dict:
        """A governed KPI per unit and the rollup, for a date range, as the owner (narrowed to `scope_ids`)."""
        client = self._client("tenant", settings().mcp_tenant_url, user_id, persona)
        args = {"kpi_code": kpi_code, "start_date": start.isoformat(), "end_date": end.isoformat()}
        if scope_ids:
            args["scope_ids"] = list(scope_ids)
        async with client.session("tenant") as s:
            return _data(await s.call_tool("run_kpi", args))

    async def explain(self, user_id, persona, kpi_code, first, last, scope_ids) -> dict | None:
        """The governed driver-tree walk for the KPI over the alert's window (the tree's default baseline): its
        headline and root causes. None when no tree available to the owner's persona covers the KPI."""
        client = self._client("diagnostics", settings().mcp_diagnostics_url, user_id, persona)
        async with client.session("diagnostics") as s:
            trees = _data(await s.call_tool("list_driver_trees", {})).get("trees") or []
            tree = next((t for t in trees if kpi_code.upper() in [k.upper() for k in t.get("kpis") or []]), None)
            if not tree:
                return None
            args = {"tree_key": tree["tree_key"], "focus_first": first, "focus_last": last}
            if scope_ids:
                args["scope_ids"] = list(scope_ids)
            d = _data(await s.call_tool("diagnose", args))
        params = (d.get("citation") or {}).get("params") or {}
        return {"tree_key": tree["tree_key"], "tree_name": tree.get("name"), "headline": d.get("headline") or "",
                "root_causes": [{k: c.get(k) for k in ("node_id", "label", "role", "share_of_root", "confidence",
                                                       "path_text", "hotspot") if c.get(k) is not None}
                                for c in (d.get("root_causes") or [])[:3]],
                "baseline": params.get("baseline"), "baseline_periods": params.get("baseline_periods"),
                "focus_periods": params.get("focus_periods"), "scope": params.get("scope")}
