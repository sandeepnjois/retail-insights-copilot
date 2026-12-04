"""MCP server `diagnostics`: walks the organisation's KPI driver trees to explain why a KPI moved.

    Diagnostic Analyst (A2A) ──MCP──► list_driver_trees  trees granted to the user's persona: KPIs, nodes, guidance
                                      diagnose           walk a tree for a period vs a baseline (diagnostics/engine.py)
                                                         ─► every node's value, change, contribution and status, the
                                                            root causes with their path, hotspot segments; cited [D#]
                                      drill_driver       one node's change by any dimension of its data (within a
                                                         segment, e.g. products within a category)
                                      driver_trend       one node and its drivers week by week (when did it start?)

The registry (app.driver_trees) is read on every call, so enabling, disabling, re-granting or editing a tree on the
admin screen applies to the next question. Every query passes the SQL guard and runs read-only under the user's
row-level security; the user and persona come from the trusted headers set by the API, never from the LLM.

Run:  uv run python -m retail_insights_copilot.mcp_servers.diagnostics     (http://127.0.0.1:8106/mcp)
"""

from __future__ import annotations

import json
import time

from retail_insights_copilot import observability as obs
from retail_insights_copilot.diagnostics.engine import (Diagnoser, DiagnosisError, Window, fmt_delta, fmt_value,
                                                        node_rows, segment_rows, weeks_label)
from retail_insights_copilot.diagnostics.repository import TreeRegistry
from retail_insights_copilot.diagnostics.tree import DriverTree, Node, parse_tree
from retail_insights_copilot.mcp_servers.common import (Context, caller, new_server, pools, scoped_query, serve,
                                                        settings)
from retail_insights_copilot.security.sql_guard import SqlRejected, check_sql

mcp = new_server("diagnostics", instructions=(
    "Explain why a KPI moved by walking the organisation's driver trees: governed blueprints of how each KPI breaks "
    "down into drivers. list_driver_trees shows the trees this user may use; diagnose walks one for a period against "
    "a baseline and returns the drivers that explain the move, with their contributions and the segments where the "
    "move sits; drill_driver and driver_trend give extra evidence for one driver."))

LLM_SEGMENTS = 4          # segments per breakdown shown to the agent (the user sees all of them)


async def _trees(ctx: Context):
    scope = await caller(ctx)
    reg = TreeRegistry(pools(ctx).meta)
    rows = await reg.available_for_user(scope.user_id, scope.persona)
    trees: dict[str, DriverTree] = {}
    for r in rows:
        try:
            trees[r["tree_key"]] = parse_tree(r["definition"])
        except Exception:  # noqa: BLE001 - a stored tree that no longer validates is skipped, not fatal
            obs.annotate({"diagnostics.invalid_tree": r["tree_key"]})
    return scope, trees


async def _tables(ctx: Context) -> set[str]:
    return await TreeRegistry(pools(ctx).meta).tenant_tables()


def _runner(ctx: Context, scope, allowed: set[str], used: set[str]):
    async def run(sql: str) -> list[dict]:
        try:
            checked = check_sql(sql, allowed)
        except SqlRejected as e:
            raise DiagnosisError(f"The tree's query was rejected by the SQL guard ({e}); ask an admin to fix the tree.") from e
        used.update(checked.tables)
        _, rows, _ = await scoped_query(pools(ctx).agent, scope, checked.sql)
        return rows
    return run


def _tree(trees: dict[str, DriverTree], key: str) -> DriverTree:
    if key not in trees:
        raise ValueError(f"No driver tree '{key}' is available to this user. Available: {', '.join(trees) or 'none'}.")
    return trees[key]


def _outline(n: Node, depth: int = 0, op: str = "") -> list[str]:
    bits = [f"{n.unit}", "lower is better" if n.direction == "lower_is_better" else "higher is better"]
    if n.kpi:
        bits.append(f"KPI {n.kpi}")
    if n.segments:
        bits.append("segments: " + ", ".join(n.segments))
    lines = [f"{'  ' * depth}- {op}{n.id}: {n.label}" + (f" ({'; '.join(bits)})" if not n.component else
                                                         f" ({n.component} effect)")]
    for c in n.children:
        sym = {"multiplicative": "× " if c.exponent == 1 else "÷ ", "additive": "+ " if c.sign == 1 else "− "}.get(
            n.decomposition or "", "")
        lines += _outline(c, depth + 1, sym)
    for d in n.drivers:
        lines += _outline(d, depth + 1, f"~({'+' if d.effect == 'positive' else '−'}) ")
    return lines


def _card(t: DriverTree) -> dict:
    return {"tree_key": t.key, "name": t.name, "description": t.description, "kpis": t.kpis, "version": t.version,
            "default_baseline": t.baseline, "questions": t.questions,
            "decomposition": {"multiplicative": "parent = product of children (÷ = divides)",
                              "additive": "parent = sum of children", "mix_rate": f"split by {t.root.mix_dimension}"}
            .get(t.root.decomposition or "", ""),
            "outline": "\n".join(_outline(t.root)), "guidance": t.root.guidance}


@mcp.tool(title="Driver trees")
async def list_driver_trees(ctx: Context) -> dict:
    """The driver trees this user may use: which KPIs each explains, its nodes (how the KPI breaks down: × multiply,
    ÷ divide, + add, ~ influence with its expected effect), the segments each node can be broken down by, the
    default baseline and example questions."""
    scope, trees = await _trees(ctx)
    obs.annotate({"diagnostics.available": ",".join(trees)})
    return {"trees": [_card(t) for t in trees.values()], "data_scope": list(scope.stores),
            "note": "Weeks are fiscal weeks. Leave store_ids out to cover the user's whole data access."
            if trees else "No driver trees are available to this user."}


def _compact(o: dict, explored: bool) -> dict:
    """A node as the agent sees it: numbers, status, where the move sits, and the guidance for nodes on the path."""
    out = {"id": o["id"], "summary": _summary(o)}
    out.update({k: o[k] for k in ("label", "unit", "op", "status", "value", "baseline", "delta", "pct_change",
                                  "contribution", "corr") if o.get(k) is not None})
    if o.get("role"):
        out["role"] = o["role"]
    if o.get("hotspot"):
        out["hotspot"] = o["hotspot"]
    if explored:
        if o.get("segments"):
            out["segments"] = [{"by": b["dimension"], "top": [
                {k: v for k, v in i.items() if k in ("segment", "value", "baseline", "contribution", "share_of_movement")}
                for i in b["items"][:LLM_SEGMENTS]]} for b in o["segments"][:2]]
        if o.get("guidance"):
            out["guidance"] = o["guidance"]
        if o.get("sop_refs"):
            out["sop_refs"] = o["sop_refs"]
    return out


STATUS_WORDS = {"focus": "the KPI asked about", "root_cause": "ROOT CAUSE", "driver": "on the path to a root cause",
                "offset": "moved against the change (offsetting)", "minor": "moved, but explains little",
                "stable": "did not move materially", "not_checked": "not checked (its parent did not move)"}


def _summary(o: dict) -> str:
    """One readable line per node, with units, so numbers are quoted correctly."""
    if o["relation"] in ("mix", "rate"):
        t = f"{o['label']}: effect {fmt_delta(o['parent_unit'], o['contribution'])} on its parent"
    else:
        t = (f"{o['label']}: {fmt_value(o['unit'], o['value'])} vs {fmt_value(o['unit'], o['baseline'])} "
             f"({fmt_delta(o['unit'], o['delta'])}"
             + (f", {o['pct_change']:+.1f}%" if o.get("pct_change") is not None and o["unit"] != "percent" else "") + ")")
        if o.get("contribution") is not None and o["relation"] in ("multiplicative", "additive"):
            t += f"; worth {fmt_delta(o['parent_unit'], o['contribution'])} of its parent's change"
    if o.get("share") is not None and o["relation"] not in ("root", "influence"):
        pct = round(o["share"] * 100)
        t += (f" = more than all of the parent's change ({pct}%; other drivers offset part of it)" if pct > 100
              else f" = against the parent's change ({pct}%)" if pct < 0 else f" = {pct}% of the parent's change")
    if o.get("hotspot"):
        h = o["hotspot"]
        t += f"; concentrated in {h['label'].lower()} {h['segment']} ({round(h['share'] * 100)}% of the movement)"
        if h.get("within"):
            t += f", within it {h['within']['segment']} ({round(h['within']['share'] * 100)}%)"
    if o["relation"] == "influence" and o.get("corr") is not None:
        t += f"; weekly co-movement with its parent {o['corr']:+.2f}"
    return f"{t} - {STATUS_WORDS.get(o['status'], o['status'])}" + (
        " (offsetting branch)" if o.get("role") == "offsetting" else "")


def _period_text(w: Window) -> str:
    stores = ", ".join(w.focus_stores)
    return f"{w.focus_label()} vs {w.base_label()} ({stores})"


async def _window(d: Diagnoser, tree: DriverTree, focus_first_week: int, focus_last_week: int, baseline: str,
                  baseline_first_week: int | None, baseline_last_week: int | None, store_ids: list[str] | None) -> Window:
    kind = None if baseline in ("", "default") else baseline
    if kind not in (None, "previous", "rest", "peers", "weeks"):
        raise ValueError("baseline must be one of: default, previous, rest, peers, weeks")
    try:
        return await d.window(focus_first_week, focus_last_week, kind, baseline_first_week, baseline_last_week,
                              store_ids or None)
    except DiagnosisError as e:
        raise ValueError(str(e)) from None


@mcp.tool(title="Diagnosis")
async def diagnose(ctx: Context, tree_key: str, focus_first_week: int, focus_last_week: int,
                   baseline: str = "default", baseline_first_week: int | None = None,
                   baseline_last_week: int | None = None, store_ids: list[str] | None = None,
                   start_node: str | None = None) -> dict:
    """Walk a driver tree to explain why its KPI moved in the focus weeks compared with a baseline. Returns the
    headline, the root causes (each with its path down the tree, its share of the top-level change, the segment where
    it is concentrated and a confidence grade), offsetting drivers, the plan when the KPI has one, and every node with
    value, baseline, change, contribution and status. The tree is shown to the user as an interactive diagram.

    Args:
        tree_key: a tree from list_driver_trees.
        focus_first_week, focus_last_week: the fiscal weeks to explain (one week: the same number twice).
        baseline: what to compare with. "default" (the tree's default), "previous" (the same number of weeks just
            before), "rest" (all other weeks of data), "peers" (the user's other stores over the same weeks; needs
            store_ids), or "weeks" (give baseline_first_week and baseline_last_week).
        store_ids: stores to diagnose; leave out for the user's whole data access.
        start_node: a node id to start from instead of the top (e.g. a KPI that sits inside the tree).
    """
    scope, trees = await _trees(ctx)
    tree = _tree(trees, tree_key)
    used: set[str] = set()
    d = Diagnoser(tree, _runner(ctx, scope, await _tables(ctx), used), list(scope.stores))
    w = await _window(d, tree, focus_first_week, focus_last_week, baseline, baseline_first_week, baseline_last_week,
                      store_ids)
    t0 = time.perf_counter()
    try:
        res = await d.diagnose(w, start_node)
    except DiagnosisError as e:
        raise ValueError(str(e)) from None
    res["comparisons"] = await d.comparisons(w, start_node)
    ms = int((time.perf_counter() - t0) * 1000)
    obs.annotate({"diagnostics.tree": tree.key, "diagnostics.queries": len(d.queries),
                  "diagnostics.root_causes": ",".join(c["node_id"] for c in res["root_causes"])})
    start = res["nodes"][0]
    title = f"Driver tree: {start['label']}, {_period_text(w)}"
    cols, rows = node_rows(res)
    params = {"tree_key": tree.key, "tree_version": tree.version, "start_node": res["start_node"],
              "focus_weeks": [w.focus_weeks[0], w.focus_weeks[-1]], "baseline": w.baseline,
              "baseline_weeks": res["period"]["baseline"]["weeks"], "stores": w.focus_stores,
              "baseline_stores": w.base_stores}
    explored = {"focus", "driver", "root_cause", "offset"}
    by_id = {o["id"]: o for o in res["nodes"]}

    # evidence tables: where each root cause sits (its primary breakdown), cited separately so they can be charted
    results = []
    for c in res["root_causes"][:3]:
        o = by_id[c["node_id"]]
        for bd in o.get("segments", [])[:1]:
            scols, srows = segment_rows(bd, o["unit"])
            unit = o["parent_unit"] if o["relation"] in ("mix", "rate") else o["unit"]
            results.append({"columns": scols, "rows": srows, "row_count": len(srows), "unit": unit,
                            "citation": {"kind": "driver_segments", "key": json.dumps({**params, "node": o["id"],
                                         "by": bd["dimension"]}, sort_keys=True),
                                         "title": f"{o['label']}: change by {bd['label'].lower()}, {_period_text(w)}",
                                         "tables": sorted(used), "row_count": len(srows), "scope": w.focus_stores,
                                         "params": params, "node_id": o["id"], "dimension": bd["dimension"]}})
    citation = {"kind": "diagnosis", "key": json.dumps(params, sort_keys=True), "title": title,
                "tables": sorted(used), "sql": d.queries[0] if d.queries else None, "queries": d.queries,
                "row_count": len(rows), "scope": w.focus_stores, "params": params, "duration_ms": ms,
                "tree_key": tree.key, "tree_version": tree.version, "tree": res}
    return {"citation": citation, "headline": res["headline"], "period": res["period"], "plan": res["plan"],
            "comparisons": res["comparisons"],
            "root_causes": [{k: v for k, v in c.items() if k != "path"} for c in res["root_causes"]],
            "offsets": res["offsets"], "baseline_scaled": res["baseline_scaled"],
            "nodes": [_compact(o, o["status"] in explored) for o in res["nodes"]],
            "columns": cols, "rows": rows, "row_count": len(rows), "results": results,
            "note": ("Sums in the baseline are put on the focus period's scale (same number of store-weeks)."
                     if res["baseline_scaled"] else "")}


@mcp.tool(title="Drill-down")
async def drill_driver(ctx: Context, tree_key: str, node_id: str, dimension: str, focus_first_week: int,
                       focus_last_week: int, baseline: str = "default", baseline_first_week: int | None = None,
                       baseline_last_week: int | None = None, store_ids: list[str] | None = None,
                       filters: dict[str, str] | None = None) -> dict:
    """Break one node's change down by a dimension of its data, optionally within a segment (filters), e.g. the
    products within the category where a stock-out sits: {"category": "Footwear"} with dimension "product". Use the
    same period and baseline as the diagnosis. Returns each segment's value, baseline, contribution and share.

    Args:
        tree_key, node_id: the tree and the node (ids from the diagnosis or list_driver_trees).
        dimension: one of the dimensions of the node's source (the error lists them if unsure).
        filters: optional {dimension: segment} to drill within.
    """
    scope, trees = await _trees(ctx)
    tree = _tree(trees, tree_key)
    used: set[str] = set()
    d = Diagnoser(tree, _runner(ctx, scope, await _tables(ctx), used), list(scope.stores))
    w = await _window(d, tree, focus_first_week, focus_last_week, baseline, baseline_first_week, baseline_last_week,
                      store_ids)
    try:
        res = await d.drill(w, node_id, dimension, filters)
    except DiagnosisError as e:
        raise ValueError(str(e)) from None
    bd = res["breakdown"]
    cols, rows = segment_rows(bd, res["node"]["unit"])
    within = "".join(f" within {v}" for _, v in (filters or {}).items())
    title = f"{res['node']['label']}: change by {bd['label'].lower()}{within}, {_period_text(w)}"
    params = {"tree_key": tree.key, "node": node_id, "by": bd["dimension"], "filters": filters or {},
              "focus_weeks": [w.focus_weeks[0], w.focus_weeks[-1]], "baseline": w.baseline, "stores": w.focus_stores}
    return {"citation": {"kind": "driver_segments", "key": json.dumps(params, sort_keys=True), "title": title,
                         "tables": sorted(used), "sql": d.queries[-1] if d.queries else None, "row_count": len(rows),
                         "scope": w.focus_stores, "params": params, "node_id": node_id, "dimension": bd["dimension"]},
            "node": res["node"], "dimension": bd["dimension"], "total_change": bd["total_change"],
            "columns": cols, "rows": rows, "row_count": len(rows)}


@mcp.tool(title="Driver trend")
async def driver_trend(ctx: Context, tree_key: str, node_id: str, first_week: int, last_week: int,
                       store_ids: list[str] | None = None) -> dict:
    """One node and its direct drivers week by week over a range of fiscal weeks: when the move started, whether the
    drivers moved first, and whether it has recovered.

    Args:
        tree_key, node_id: the tree and the node.
        first_week, last_week: the fiscal weeks to show (typically the focus and baseline weeks together).
    """
    scope, trees = await _trees(ctx)
    tree = _tree(trees, tree_key)
    used: set[str] = set()
    d = Diagnoser(tree, _runner(ctx, scope, await _tables(ctx), used), list(scope.stores))
    stores = store_ids or list(scope.stores)
    if any(s not in scope.stores for s in stores):
        raise PermissionError("Outside the user's data access.")
    lo, hi = sorted((first_week, last_week))
    w = Window(list(range(lo, hi + 1)), [], stores, stores, "weeks")
    try:
        res = await d.trend(w, node_id)
    except DiagnosisError as e:
        raise ValueError(str(e)) from None
    title = f"{res['node']['label']} and its drivers by week, {weeks_label(w.focus_weeks)} ({', '.join(stores)})"
    for r in res["rows"]:
        r.pop("period", None)
    cols = [c for c in res["columns"] if c != "period"]
    params = {"tree_key": tree.key, "node": node_id, "weeks": [lo, hi], "stores": stores}
    return {"citation": {"kind": "driver_segments", "key": json.dumps({**params, "trend": True}, sort_keys=True),
                         "title": title, "tables": sorted(used), "sql": d.queries[0] if d.queries else None,
                         "row_count": len(res["rows"]), "scope": stores, "params": params, "node_id": node_id},
            "node": res["node"], "labels": res["labels"], "columns": cols, "rows": res["rows"],
            "row_count": len(res["rows"])}


def main() -> None:
    serve(mcp, settings().mcp_diagnostics_port)


if __name__ == "__main__":
    main()
