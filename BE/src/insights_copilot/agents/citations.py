"""Citation bookkeeping shared by the specialists and the orchestrator.

Every MCP tool result carries a `citation` (what data / which knowledge section / which uploaded file
produced it). The collector gives each distinct source a short id ([D1] data, [S1] knowledge section, [U1] user
upload, [M1] model estimate) that the LLM cites inline;
the ids are unique across one assistant turn, even when several agents contribute.
"""

from __future__ import annotations

import json


def citation_key(c: dict) -> str:
    if c.get("key"):                    # the tool gave the result its own identity (e.g. a driver-tree diagnosis)
        return f"{c.get('kind')}:{c['key']}"
    if c.get("kind") == "knowledge":
        return f"knowledge:{c.get('doc_id')}:{c.get('section')}"
    if c.get("kind") == "doc":
        return f"doc:{c.get('upload_id')}:{c.get('location')}"
    if c.get("kind") == "model":
        return f"model:{c.get('model_key')}:{c.get('model_version')}:{json.dumps(c.get('inputs', {}), sort_keys=True)}"
    if c.get("kind") == "kpi":
        return f"kpi:{c.get('kpi_code')}:{json.dumps(c.get('params', {}), sort_keys=True)}"
    return f"sql:{' '.join(str(c.get('sql', '')).split())}"


class CitationCollector:
    def __init__(self, prefix: str, start: int = 1):
        self.prefix, self.next = prefix, start
        self.items: list[dict] = []
        self._by_key: dict[str, dict] = {}

    def add(self, citation: dict, agent: str, result: dict | None = None) -> str:
        key = citation_key(citation)
        if key in self._by_key:
            return self._by_key[key]["id"]
        item = {"id": f"{self.prefix}{self.next}", "agent": agent, **citation}
        if result and result.get("rows"):
            item["result"] = result
        self.next += 1
        self._by_key[key] = item
        self.items.append(item)
        return item["id"]


def describe(c: dict) -> str:
    """One line per source, as shown to the orchestrator LLM."""
    if c.get("kind") == "knowledge":
        return f"[{c['id']}] {c.get('title')} ({c.get('doc_id')} v{c.get('version')})"
    if c.get("kind") == "doc":
        return f"[{c['id']}] uploaded file {c.get('filename')}, {c.get('location')}"
    if c.get("kind") == "kpi_catalog":
        names = ", ".join(k.get("name", "") for k in c.get("kpis") or [])
        return f"[{c['id']}] {c.get('title')} - the governed KPI catalog (definitions, formulas, targets): {names}"
    if c.get("kind") == "doc_sql":
        res = c.get("result") or {}
        cols = f"; chartable columns: {', '.join(res.get('columns', []))} ({len(res.get('rows', []))} rows)" if res else ""
        return f"[{c['id']}] {c.get('title')} - query over uploaded {', '.join(c.get('files', []))}{cols}"
    if c.get("kind") == "diagnosis":
        tree = c.get("tree") or {}
        causes = "; ".join(x.get("label", "") for x in tree.get("root_causes", [])[:3]) or "none found"
        return (f"[{c['id']}] {c.get('title')} - DRIVER-TREE DIAGNOSIS (tree {c.get('tree_key')} "
                f"v{c.get('tree_version')}; root causes: {causes}); shown to the user as an interactive tree")
    if c.get("kind") == "model":
        res = c.get("result") or {}
        cols = f"; chartable columns: {', '.join(res.get('columns', []))} ({len(res.get('rows', []))} rows)" if res else ""
        return (f"[{c['id']}] {c.get('title')} - MODEL ESTIMATE (not actuals) from {c.get('model_name')} "
                f"v{c.get('model_version')}{cols}")
    tables = ", ".join(c.get("tables", []))
    res = c.get("result") or {}
    cols = f"; chartable columns: {', '.join(res.get('columns', []))} ({len(res.get('rows', []))} rows)" if res else ""
    return f"[{c['id']}] {c.get('title')} - tables: {tables}{cols}"
