"""Diagnose a KPI move by walking a driver tree: deterministic, explainable, the same walk every time.

    window   focus periods (+ scope units) vs a baseline: the previous periods of equal length, the rest of the data
             window, explicit periods, or peer units over the same periods. Sums are put on the focus side's scale (same
             number of unit-periods) so windows of different lengths compare fairly; ratios need no scaling.
    measure  every node's governed measure, from one grouped query per (source, dimension): unit × period [× segment]
             sums, combined in Python (all measures are additive: SUM / COUNT)
    walk     from the node asked about, down the tree:
               identity children   attribution of the node's change to each child
                                     multiplicative  LMDI: L(P1, P0) · exponent · ln(c1 / c0); sums to the change exactly
                                     additive        sign · Δchild
                                     mix_rate        Σ (w1 − w0)(r0 − R0)  +  Σ w1 (r1 − r0)  along one dimension
               influence drivers   moved materially, in the direction that explains the node (effect sign), plus the
                                   per-period correlation as supporting evidence
               segments            the node's change by each dimension (sum: Δ per segment; ratio: mix + rate per
                                   segment); the dimension where one segment explains the most is the primary one
                                   (explanatory power + succinctness), and a segment explaining ≥ hotspot_share is a
                                   hotspot, drilled once more within it by the other dimensions
             A child is followed when it explains ≥ min_share of the node's change (or, for a node that didn't move,
             when it moved itself: changes that cancel out); at most max_branches per node, max_depth deep.
    result   every node with value, baseline, change, contribution and status (root_cause, driver, offset, minor,
             stable, not_checked); the root causes with their path, share of the top-level change, hotspot and a
             confidence grade; a node table for citation.

The engine knows nothing about the domain or the database: it gets a tree, a `run(sql) -> rows` callable (the MCP
server runs it under the user's row-level security; tests run it on DuckDB) and the words for its labels (Words: what a
period and a scope unit are called, from the use-case pack).
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from insights_copilot.diagnostics.tree import DriverTree, Node, Source, Value

Runner = Callable[[str], Awaitable[list[dict]]]
EPS = 1e-9


class DiagnosisError(ValueError):
    """A request the engine can't serve (unknown node, period outside the data, ...); the message is for the agent."""


# ---------------------------------------------------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Words:
    """What labels call a period and a scope unit (the use-case pack's binding words), and the period column name
    used in trend rows."""
    period: str = "period"
    periods: str = "periods"
    unit: str = "unit"
    units: str = "units"
    column: str = "period"


@dataclass
class Window:
    focus_periods: list[int]
    base_periods: list[int]
    focus_scope: list[str]
    base_scope: list[str]
    baseline: str                  # previous | rest | periods | peers
    note: str = ""
    words: Words = field(default_factory=Words)

    @property
    def lo(self) -> int:
        return min(self.focus_periods + self.base_periods)

    @property
    def hi(self) -> int:
        return max(self.focus_periods + self.base_periods)

    def focus_label(self) -> str:
        return periods_label(self.focus_periods, self.words)

    def base_label(self) -> str:
        if self.baseline == "peers":
            return f"other {self.words.units} ({', '.join(self.base_scope)}), same {self.words.periods}"
        return periods_label(self.base_periods, self.words)

    def describe(self) -> dict:
        return {"focus": {"periods": [self.focus_periods[0], self.focus_periods[-1]], "scope": self.focus_scope,
                          "label": self.focus_label()},
                "baseline": {"kind": self.baseline, "periods": period_ranges(self.base_periods),
                             "scope": self.base_scope, "label": self.base_label()},
                "note": self.note}


def period_ranges(periods: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for w in sorted(periods):
        if out and w == out[-1][1] + 1:
            out[-1][1] = w
        else:
            out.append([w, w])
    return out


def periods_label(periods: list[int], words: Words = Words()) -> str:
    parts = [f"{a}" if a == b else f"{a}-{b}" for a, b in period_ranges(periods)]
    return f"{words.period if len(periods) == 1 else words.periods} " + ", ".join(parts)


# ---------------------------------------------------------------------------------------------------------------------
# Number formatting (for path texts and the node table)
# ---------------------------------------------------------------------------------------------------------------------
CURRENCY = "$"      # symbol for `currency` nodes; the caller sets the use-case pack's (diagnostics/repository.py)


def fmt_value(unit: str, v: float | None) -> str:
    if v is None:
        return "n/a"
    if unit == "currency":
        return f"{CURRENCY}{v:,.0f}" if abs(v) >= 1000 else f"{CURRENCY}{v:,.2f}"
    if unit == "percent":
        return f"{v:.1f}%"
    if unit == "count":
        return f"{v:,.0f}"
    if unit == "hours":
        return f"{v:,.0f} h"
    return f"{v:,.2f}"


def fmt_delta(unit: str, d: float | None) -> str:
    if d is None:
        return "n/a"
    s = "+" if d >= 0 else "-"
    a = abs(d)
    if unit == "currency":
        c = CURRENCY
        return f"{s}{c}{a / 1000:,.1f}k" if a >= 10000 else f"{s}{c}{a:,.0f}" if a >= 100 else f"{s}{c}{a:,.2f}"
    if unit == "percent":
        return f"{s}{a:.2f} pts" if a < 1 else f"{s}{a:.1f} pts"
    if unit in ("count", "hours"):
        return f"{s}{a:,.0f}{' h' if unit == 'hours' else ''}"
    return f"{s}{a:,.2f}"


def _r(v: float | None, n: int = 4) -> float | None:
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), n)


def logmean(a: float, b: float) -> float | None:
    if a <= 0 or b <= 0:
        return None
    if abs(a - b) < 1e-12 * max(a, b):
        return a
    return (a - b) / (math.log(a) - math.log(b))


def pearson(xs: list[float], ys: list[float]) -> float | None:
    pts = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    if len(pts) < 5:
        return None
    mx = sum(x for x, _ in pts) / len(pts)
    my = sum(y for _, y in pts) / len(pts)
    sxy = sum((x - mx) * (y - my) for x, y in pts)
    sxx = sum((x - mx) ** 2 for x, _ in pts)
    syy = sum((y - my) ** 2 for _, y in pts)
    if sxx < EPS or syy < EPS:
        return None
    return sxy / math.sqrt(sxx * syy)


def _sign(x: float | None) -> int:
    return 0 if x is None or abs(x) < EPS else (1 if x > 0 else -1)


# ---------------------------------------------------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------------------------------------------------
@dataclass
class _Side:
    totals: dict[str, float] = field(default_factory=dict)      # measure alias -> total
    units: set = field(default_factory=set)                       # distinct (unit, period)


class Diagnoser:
    def __init__(self, tree: DriverTree, run: Runner, scope_ids: list[str], words: Words = Words()):
        self.tree = tree
        self.words = words
        self.run = run
        self.scope = list(scope_ids)
        self.policy = tree.policy
        # measure expression -> alias, per source (one grouped query carries every measure of that source)
        self.aliases: dict[str, dict[str, str]] = {s: {} for s in tree.sources}
        for n in tree.root.walk():
            for src, val in ((n.source, n.value), ((n.plan.source if n.plan else None), n.plan)):
                if src and val:
                    for expr in val.measures():
                        self.aliases[src].setdefault(expr, f"m{len(self.aliases[src])}")
        self._frames: dict[tuple, list[dict]] = {}
        self._lock = asyncio.Lock()
        self.queries: list[str] = []

    # -- data ---------------------------------------------------------------------------------------------------------
    def sql(self, source: str, lo: int, hi: int, dim: str | None = None,
            filters: tuple[tuple[str, str], ...] = ()) -> str:
        s: Source = self.tree.sources[source]
        cols = [f"{s.scope} AS scope_key", f"{s.period} AS period_key"]
        if dim:
            cols.append(f"{s.dimensions[dim].expr} AS seg_key")
        cols += [f"{expr} AS {alias}" for expr, alias in self.aliases[source].items()]
        where = [f"{s.period} BETWEEN {int(lo)} AND {int(hi)}"]
        for d, v in filters:
            where.append(f"{s.dimensions[d].expr} = '{str(v).replace(chr(39), chr(39) * 2)}'")
        group = "1, 2, 3" if dim else "1, 2"
        return f"SELECT {', '.join(cols)} FROM {s.from_} WHERE {' AND '.join(where)} GROUP BY {group}"

    async def frame(self, source: str, lo: int, hi: int, dim: str | None = None,
                    filters: tuple[tuple[str, str], ...] = ()) -> list[dict]:
        key = (source, lo, hi, dim, filters)
        if key not in self._frames:
            q = self.sql(source, lo, hi, dim, filters)
            rows = await self.run(q)
            self.queries.append(q)
            self._frames[key] = rows
        return self._frames[key]

    async def data_periods(self) -> tuple[int, int]:
        s = self.tree.sources[self.tree.root.source or next(iter(self.tree.sources))]
        rows = await self.run(f"SELECT MIN({s.period}) AS lo, MAX({s.period}) AS hi FROM {s.from_}")
        if not rows or rows[0].get("lo") is None:
            raise DiagnosisError("No data is available for this tree in your data access.")
        return int(rows[0]["lo"]), int(rows[0]["hi"])

    @staticmethod
    def _sides(rows: list[dict], w: Window, by_seg: bool = False) -> tuple[dict, dict]:
        """(focus, baseline) -> {segment or None: _Side}"""
        fw, bw, fs, bs = set(w.focus_periods), set(w.base_periods), set(w.focus_scope), set(w.base_scope)
        out: tuple[dict, dict] = ({}, {})
        for r in rows:
            wk, st = int(r["period_key"]), str(r["scope_key"])
            seg = (str(r["seg_key"]) if r.get("seg_key") is not None else "(none)") if by_seg else None
            for i, (periods, units) in enumerate(((fw, fs), (bw, bs))):
                if wk in periods and st in units:
                    side = out[i].setdefault(seg, _Side())
                    side.units.add((st, wk))
                    for k, v in r.items():
                        if k.startswith("m") and k[1:].isdigit() and v is not None:
                            side.totals[k] = side.totals.get(k, 0.0) + float(v)
        return out

    def _value(self, source: str, val: Value, side: _Side | None, scale: float = 1.0) -> float | None:
        if side is None:
            return None
        a = self.aliases[source]
        if val.sum is not None:
            return side.totals.get(a[val.sum], 0.0) * scale
        den = side.totals.get(a[val.den], 0.0)
        if abs(den) < EPS:
            return None
        return side.totals.get(a[val.num], 0.0) / den * val.scale

    async def _base(self, source: str, w: Window) -> tuple[_Side | None, _Side | None, float]:
        """Focus side, baseline side and the factor that puts baseline sums on the focus scale."""
        f, b = self._sides(await self.frame(source, w.lo, w.hi), w)
        fs, bs = f.get(None), b.get(None)
        k = (len(fs.units) / len(bs.units)) if fs and bs and bs.units else 1.0
        return fs, bs, k

    # -- node statistics --------------------------------------------------------------------------------------------
    def _material(self, n: Node, delta: float | None, base: float | None) -> bool:
        if delta is None:
            return False
        m = n.material
        if m is None or (m.pct is None and m.abs is None):
            if n.unit == "percent":
                return abs(delta) >= self.policy.default_material_abs_pct_points
            return bool(base) and abs(delta / base) * 100 >= self.policy.default_material_pct
        hit = False
        if m.abs is not None:
            hit = hit or abs(delta) >= m.abs
        if m.pct is not None and base:
            hit = hit or abs(delta / base) * 100 >= m.pct
        return hit

    async def stats(self, n: Node, w: Window) -> dict:
        fs, bs, k = await self._base(n.source, w)
        f = self._value(n.source, n.value, fs)
        b = self._value(n.source, n.value, bs, scale=k if n.value.sum is not None else 1.0)
        delta = None if f is None or b is None else f - b
        pct = None if delta is None or not b else delta / abs(b) * 100
        material = self._material(n, delta, b)
        good = 1 if n.direction == "higher_is_better" else -1
        return {"value": f, "baseline": b, "delta": delta, "pct_change": pct, "material": material,
                "adverse": material and _sign(delta) * good < 0, "scaled": n.value.sum is not None and abs(k - 1) > 1e-6}

    async def per_period(self, n: Node, w: Window) -> dict[int, float | None]:
        """The node per period over the window, for the focus units (for correlation and trends)."""
        rows = await self.frame(n.source, w.lo, w.hi)
        out: dict[int, float | None] = {}
        fs = set(w.focus_scope)
        by_period: dict[int, _Side] = {}
        for r in rows:
            if str(r["scope_key"]) not in fs:
                continue
            side = by_period.setdefault(int(r["period_key"]), _Side())
            for kk, v in r.items():
                if kk.startswith("m") and kk[1:].isdigit() and v is not None:
                    side.totals[kk] = side.totals.get(kk, 0.0) + float(v)
        for wk in sorted(by_period):
            out[wk] = self._value(n.source, n.value, by_period[wk])
        return out

    # -- segment breakdowns -----------------------------------------------------------------------------------------
    async def breakdown(self, n: Node, dim: str, w: Window, filters: tuple[tuple[str, str], ...] = ()) -> dict:
        """The node's change by the segments of one dimension (within `filters`, if any), ranked."""
        return self._rank(n, dim, await self._segment_items(n, dim, w, filters), filters)

    async def _segment_items(self, n: Node, dim: str, w: Window,
                             filters: tuple[tuple[str, str], ...] = ()) -> list[dict]:
        """Every segment's value, baseline and contribution (for a ratio: its mix and rate effects); unranked, untrimmed."""
        rows = await self.frame(n.source, w.lo, w.hi, dim, filters)
        f, b = self._sides(rows, w, by_seg=True)
        _, _, k = await self._base(n.source, w)
        a = self.aliases[n.source]
        segs = sorted(set(f) | set(b))
        items = []
        if n.value.sum is not None:
            for s in segs:
                fv = f[s].totals.get(a[n.value.sum], 0.0) if s in f else 0.0
                bv = b[s].totals.get(a[n.value.sum], 0.0) * k if s in b else 0.0
                items.append({"segment": s, "value": fv, "baseline": bv, "delta": fv - bv, "contribution": fv - bv})
        else:
            num, den, sc = a[n.value.num], a[n.value.den], n.value.scale
            fn = {s: f[s].totals.get(num, 0.0) for s in f}
            fd = {s: f[s].totals.get(den, 0.0) for s in f}
            bn = {s: b[s].totals.get(num, 0.0) for s in b}
            bd = {s: b[s].totals.get(den, 0.0) for s in b}
            tf, tb = sum(fd.values()), sum(bd.values())
            r_tot_b = (sum(bn.values()) / tb * sc) if abs(tb) > EPS else None
            for s in segs:
                wf = fd.get(s, 0.0) / tf if abs(tf) > EPS else 0.0
                wb = bd.get(s, 0.0) / tb if abs(tb) > EPS else 0.0
                rf = fn[s] / fd[s] * sc if abs(fd.get(s, 0.0)) > EPS else None
                rb = bn[s] / bd[s] * sc if abs(bd.get(s, 0.0)) > EPS else None
                rb_eff = rb if rb is not None else rf
                mix = (wf - wb) * ((rb_eff or 0.0) - (r_tot_b or 0.0)) if r_tot_b is not None else 0.0
                rate = wf * ((rf or 0.0) - (rb_eff or 0.0)) if rf is not None else 0.0
                items.append({"segment": s, "value": rf, "baseline": rb, "delta": None if rf is None or rb is None
                              else rf - rb, "weight": wf, "baseline_weight": wb, "mix": mix, "rate": rate,
                              "contribution": mix + rate})
        return items

    def _rank(self, n: Node, dim: str, items: list[dict], filters=()) -> dict:
        """Rank segments by how much of the move they explain. `share` is of the net change (can pass 100% when other
        segments moved the other way); `share_of_movement` is of all movement in the same direction (0-100%), the
        explanatory power used to pick the primary dimension and hotspots."""
        total = sum(i["contribution"] for i in items)
        sgn = _sign(total) or 1
        moving = sum(i["contribution"] for i in items if i["contribution"] * sgn > 0)
        for i in items:
            i["share"] = i["contribution"] / total if abs(total) > EPS else None
            i["share_of_movement"] = (i["contribution"] / moving if abs(moving) > EPS and i["contribution"] * sgn > 0
                                      else None)
        items.sort(key=lambda i: i["contribution"] * sgn, reverse=True)
        top = items[: self.policy.segment_top]
        rest = items[self.policy.segment_top:]
        if rest:
            c = sum(i["contribution"] for i in rest)
            top.append({"segment": f"Other ({len(rest)})", "value": None, "baseline": None, "delta": None,
                        "contribution": c, "share": c / total if abs(total) > EPS else None,
                        "share_of_movement": None, "other": True})
        src = self.tree.sources[n.source] if n.source else None
        best = top[0] if top and not top[0].get("other") else None
        return {"dimension": dim, "label": src.dimensions[dim].label if src and dim in src.dimensions else dim,
                "filters": [list(f) for f in filters], "total_change": total, "segment_count": len(items),
                "best_share": best["share_of_movement"] if best and best["share_of_movement"] is not None
                and len(items) > 1 else None,
                "items": [{k: (_r(v) if isinstance(v, float) else v) for k, v in i.items()} for i in top]}

    async def mix_rate(self, n: Node, w: Window) -> dict:
        raw = await self._segment_items(n, n.mix_dimension, w)
        mix = sum(i.get("mix") or 0.0 for i in raw)
        rate = sum(i.get("rate") or 0.0 for i in raw)

        def part(key: str) -> dict:
            items = [{"segment": i["segment"], "value": i.get("value"), "baseline": i.get("baseline"),
                      "delta": i.get("delta"), "weight": i.get("weight"), "baseline_weight": i.get("baseline_weight"),
                      "contribution": i.get(key) or 0.0} for i in raw]
            return self._rank(n, n.mix_dimension, items)
        return {"mix": mix, "rate": rate, "mix_items": part("mix"), "rate_items": part("rate")}

    # -- the walk ---------------------------------------------------------------------------------------------------
    async def diagnose(self, w: Window, start_node: str | None = None) -> dict:
        start = self.tree.node(start_node) if start_node else self.tree.root
        if start is None:
            raise DiagnosisError(f"No node '{start_node}' in tree '{self.tree.key}'. Nodes: "
                                 + ", ".join(x.id for x in self.tree.root.walk()))
        if start.component:
            raise DiagnosisError(f"'{start.id}' is a mix/rate effect, not a measure; start from its parent.")
        # one grouped query per source (all measures at once), in parallel
        await asyncio.gather(*(self.frame(s, w.lo, w.hi) for s in {x.source for x in start.walk() if x.source}))
        out: list[dict] = []
        await self._visit(start, None, "root", 0, True, 1.0, out, None, w)
        by_id = {o["id"]: o for o in out}

        def lineage(o: dict) -> list[dict]:
            path, cur = [], o
            while cur is not None:
                path.append(cur)
                cur = by_id.get(cur["parent"]) if cur["parent"] else None
            return path[::-1]

        # root causes: drivers with no driver beneath them. Under an offsetting branch (a component that moved
        # against the top-level change, e.g. conversion falling while sales rose) they are offsetting causes.
        for o in out:
            if o["status"] == "driver" and not any(c["parent"] == o["id"] and c["status"] == "driver" for c in out):
                o["status"] = "root_cause"
                o["role"] = "offsetting" if any(p["status"] == "offset" for p in lineage(o)) else "explains"
        causes = []
        for o in out:
            if o["status"] != "root_cause":
                continue
            path = lineage(o)
            # confidence: an identity path is arithmetic (high when it carries a large share of the top-level change);
            # an influence link is evidence, graded by how consistently the driver moved with its parent period by period
            # (correlation, signed by the expected effect) and by how concentrated the move is (hotspot)
            influence = [p for p in path[1:] if p["relation"] == "influence"]
            corr = [p.get("corr") for p in influence]
            hot = (o.get("hotspot") or {}).get("share") or 0
            if not influence:
                conf = "high" if abs(o.get("share_of_root") or 0) >= 0.4 else "medium"
            elif all(c is not None and c >= 0.5 for c in corr) or (
                    hot >= 0.75 and all(c is None or c >= 0 for c in corr)):
                conf = "medium"
            else:
                conf = "low"
            causes.append({"node_id": o["id"], "label": o["label"], "role": o["role"], "path": [p["id"] for p in path],
                           "path_text": " ← ".join(self._step_text(p, leaf=p is o) for p in path[1:]),
                           "share_of_root": o.get("share_of_root"), "hotspot": o.get("hotspot"),
                           "confidence": conf, "evidence": "identity" if not influence else "influence",
                           "knowledge_refs": o.get("knowledge_refs") or []})
        causes.sort(key=lambda c: (c["role"] != "explains", -abs(c["share_of_root"] or 0),
                                   {"high": 0, "medium": 1, "low": 2}[c["confidence"]]))
        offsets = [{"node_id": o["id"], "label": o["label"], "delta": o["delta"], "contribution": o.get("contribution"),
                    "share": o.get("share")} for o in out if o["status"] == "offset"]
        root = out[0]
        plan = None
        if start.plan:
            p = start.plan
            pf, _ = self._sides(await self.frame(p.source, w.lo, w.hi), w)
            pv = self._value(p.source, p, pf.get(None))
            if pv:
                plan = {"value": _r(pv), "actual": _r(root["value"]),
                        "attainment_pct": _r(root["value"] / pv * 100, 2) if root["value"] is not None and
                        start.unit != "percent" else None,
                        "gap": _r(root["value"] - pv) if root["value"] is not None else None}
        return {"tree": {"key": self.tree.key, "name": self.tree.name, "version": self.tree.version},
                "start_node": start.id, "period": w.describe(), "plan": plan,
                "headline": self._headline(root, causes, w, plan, start), "root_causes": causes, "offsets": offsets,
                "nodes": out, "policy": self.policy.model_dump(),
                "baseline_scaled": any(o.get("scaled") for o in out)}

    def _step_text(self, o: dict, leaf: bool = False) -> str:
        if o["relation"] in ("mix", "rate"):
            t = f"{o['label']} {fmt_delta(o['parent_unit'], o['contribution'])}"
        else:
            t = f"{o['label']} {fmt_delta(o['unit'], o['delta'])}"
            if o.get("pct_change") is not None and o["unit"] != "percent":
                t += f" ({o['pct_change']:+.1f}%)"
            if o.get("contribution") is not None and o["relation"] in ("multiplicative", "additive"):
                t += f", worth {fmt_delta(o['parent_unit'], o['contribution'])}"
        h = o.get("hotspot") if leaf else None
        if h:
            t += " - concentrated in"
        while h:
            t += f" {h['segment']} ({round((h['share'] or 0) * 100)}% of the movement)"
            h = h.get("within")
            if h:
                t += ", within it"
        return t

    def _headline(self, root: dict, causes: list[dict], w: Window, plan: dict | None, start: Node) -> str:
        base = (f"{root['label']} {fmt_value(root['unit'], root['value'])} vs {fmt_value(root['unit'], root['baseline'])}"
                f" ({fmt_delta(root['unit'], root['delta'])}"
                + (f", {root['pct_change']:+.1f}%" if root.get("pct_change") is not None and root["unit"] != "percent" else "")
                + f") in {w.focus_label()} vs {w.base_label()}")
        if plan and plan.get("attainment_pct") is not None:
            base += f"; {plan['attainment_pct']:.1f}% of plan"
        elif plan:
            base += f"; plan {fmt_value(start.unit, plan['value'])}"
        if plan and plan.get("gap") is not None and root["material"]:
            # the KPI moved, but landed where the plan expected: the move itself was planned (e.g. a promotion)
            in_line = self._material(start, plan["gap"], plan["value"]) is False
            if in_line:
                base += " - in line with plan, so the move was largely planned"
        if not root["material"]:
            base += ". The change is within the materiality threshold (stable)"
            if causes:
                base += ", but drivers moved in opposite directions"
        main = [c for c in causes if c["role"] == "explains"]
        against = [c for c in causes if c["role"] != "explains"]
        if main:
            base += ". Root cause" + ("s" if len(main) > 1 else "") + ": " + "; ".join(c["path_text"] for c in main[:3])
        elif root["material"]:
            base += ". None of the tree's drivers moved enough to explain it"
        if against:
            base += ". Working against it: " + "; ".join(c["path_text"] for c in against[:2])
        return base + "."

    async def _visit(self, n: Node, parent: Node | None, relation: str, depth: int, explore: bool,
                     path_share: float | None, out: list[dict], given: dict | None, w: Window) -> dict:
        pol = self.policy
        # `given`: what the parent already worked out (contribution, share, status, correlation; for a mix/rate
        # component also its effect, since a component has no measure of its own)
        st = (given or {}) if n.component else {**await self.stats(n, w), **(given or {})}
        o = {"id": n.id, "parent": parent.id if parent else None, "relation": relation, "depth": depth,
             "label": n.label, "description": n.description, "unit": n.unit, "direction": n.direction,
             "kpi": n.kpi, "guidance": n.guidance, "knowledge_refs": n.knowledge_refs,
             "effect": n.effect if relation == "influence" else None,
             "op": {"root": "", "multiplicative": "×" if n.exponent == 1 else "÷", "additive": "+" if n.sign == 1 else "−",
                    "mix": "mix", "rate": "rate", "influence": "~"}[relation],
             "parent_unit": parent.unit if parent else n.unit,
             "value": _r(st.get("value")), "baseline": _r(st.get("baseline")), "delta": _r(st.get("delta")),
             "pct_change": _r(st.get("pct_change"), 2), "material": bool(st.get("material")),
             "adverse": bool(st.get("adverse")), "scaled": bool(st.get("scaled")),
             "contribution": _r(st.get("contribution")), "share": _r(st.get("share")),
             "share_of_root": _r(path_share) if relation in ("root", "multiplicative", "additive", "mix", "rate") else None,
             "corr": _r(st.get("corr"), 3), "segments": [], "hotspot": None,
             "status": st.get("status") or ("focus" if relation == "root" else "not_checked")}
        out.append(o)
        if relation == "root":
            o["status"] = "focus"
        if not explore:
            for c in n.children:
                await self._visit(c, n, n.decomposition if not c.component else c.component, depth + 1, False,
                                  None, out, await self._component_stats(n, c, w) if c.component else None, w)
            for d in n.drivers:
                await self._visit(d, n, "influence", depth + 1, False, None, out, None, w)
            return o

        delta = st.get("contribution") if n.component else st.get("delta")   # a component's "change" is its effect
        moved = bool(st.get("material"))
        # segments (where in the business the move sits)
        if n.component:
            mr = st.get("_mix_rate") or {}
            bd = mr.get("mix_items" if n.component == "mix" else "rate_items")
            if bd:
                o["segments"] = [bd]
                self._hotspot(o, bd)
        elif n.segments and (moved or relation == "root") and delta is not None:
            bds = [await self.breakdown(n, d, w) for d in self._useful_dims(n, w)]
            bds.sort(key=lambda b: -(b["best_share"] or -1))
            o["segments"] = bds[:3]
            if bds:
                self._hotspot(o, bds[0])
                if o["hotspot"] and o["hotspot"]["share"] is not None:
                    await self._within(n, o, bds[0], w)

        # identity children
        kids: list[tuple[Node, dict]] = []
        if n.children:
            contrib: dict[str, float | None] = {}
            given_stats: dict[str, dict] = {}
            if n.decomposition == "mix_rate":
                mr = await self.mix_rate(n, w)
                for c in n.children:
                    contrib[c.id] = mr[c.component]
                    given_stats[c.id] = {"contribution": mr[c.component], "_mix_rate": mr}
            else:
                cst = {c.id: await self.stats(c, w) for c in n.children}
                given_stats = cst
                if n.decomposition == "multiplicative":
                    L = logmean(st["value"], st["baseline"]) if st.get("value") and st.get("baseline") else None
                    for c in n.children:
                        cf, cb = cst[c.id]["value"], cst[c.id]["baseline"]
                        contrib[c.id] = (L * c.exponent * math.log(cf / cb)
                                         if L is not None and cf and cb and cf > 0 and cb > 0 else None)
                else:
                    for c in n.children:
                        d = cst[c.id]["delta"]
                        contrib[c.id] = c.sign * d if d is not None else None
                known = [v for v in contrib.values() if v is not None]
                if delta is not None and known:
                    o["residual"] = _r(delta - sum(known))
            for c in n.children:
                s = given_stats[c.id]
                s["contribution"] = contrib[c.id]
                s["share"] = contrib[c.id] / delta if contrib[c.id] is not None and delta and abs(delta) > EPS else None
                if c.component:
                    s["material"] = s["share"] is not None and abs(s["share"]) >= pol.min_share
                kids.append((c, s))
            if moved:
                follow = sorted([k for k in kids if (k[1]["share"] or 0) >= pol.min_share],
                                key=lambda k: -(k[1]["share"] or 0))[: pol.max_branches]
                offsets = [k for k in kids if (k[1]["share"] or 0) <= -pol.min_share]
            else:   # the node held, but its components may have moved and cancelled out
                follow = sorted([k for k in kids if k[1].get("material") and not k[0].component],
                                key=lambda k: -abs(k[1].get("pct_change") or 0))[: pol.max_branches]
                offsets = []
            offsets = sorted(offsets, key=lambda k: k[1]["share"] or 0)[: pol.max_branches]
            for c, s in kids:
                is_offset = (c, s) in offsets
                follow_it = ((c, s) in follow or is_offset) and depth + 1 <= pol.max_depth
                s["status"] = ("offset" if is_offset else "driver" if follow_it
                               else "minor" if s.get("material") or c.component else "stable")
                ps = path_share * s["share"] if path_share is not None and s["share"] is not None else None
                await self._visit(c, n, c.component or n.decomposition, depth + 1, follow_it, ps, out, s, w)

        # influence drivers
        if n.drivers:
            period_parent = None
            dst: list[tuple[Node, dict]] = []
            for d in n.drivers:
                s = await self.stats(d, w)
                eff = 1 if d.effect == "positive" else -1
                s["consistent"] = s["material"] and delta is not None and _sign(s["delta"]) * eff == _sign(delta)
                s["opposite"] = s["material"] and delta is not None and _sign(s["delta"]) * eff == -_sign(delta)
                # per-period correlation with the node (a mix/rate effect has no such measure: use the ratio it splits)
                measured = parent if n.component else n
                if set(w.focus_scope) == set(w.base_scope) and measured is not None and measured.value:
                    if period_parent is None:
                        period_parent = await self.per_period(measured, w)
                    wd = await self.per_period(d, w)
                    common = sorted(set(period_parent) & set(wd))
                    r = pearson([period_parent[k] for k in common], [wd[k] for k in common])
                    s["corr"] = r * eff if r is not None else None    # > 0: moves the way the effect says
                dst.append((d, s))
            strength = lambda s: abs(s.get("pct_change") or 0)
            follow = sorted([x for x in dst if x[1]["consistent"]], key=lambda x: -strength(x[1]))
            follow = follow[: pol.max_branches] if (moved or relation != "root") else []
            for d, s in dst:
                follow_it = (d, s) in follow and depth + 1 <= pol.max_depth
                s["status"] = ("driver" if follow_it else "offset" if s["opposite"] and moved
                               else "minor" if s["material"] else "stable")
                await self._visit(d, n, "influence", depth + 1, follow_it, None, out, s, w)
        return o

    def _useful_dims(self, n: Node, w: Window) -> list[str]:
        """The node's segment dimensions, minus the scope-unit dimension when it can't tell anything apart (one unit
        in focus, or a peer comparison, where focus and baseline are different units by construction)."""
        src = self.tree.sources[n.source]
        by_scope = len(w.focus_scope) == 1 or w.baseline == "peers"
        return [d for d in n.segments
                if not (by_scope and " ".join(src.dimensions[d].expr.split()) == " ".join(src.scope.split()))]

    async def _component_stats(self, parent: Node, c: Node, w: Window) -> dict:
        mr = await self.mix_rate(parent, w)
        return {"contribution": mr[c.component], "_mix_rate": mr}

    def _hotspot(self, o: dict, bd: dict) -> None:
        best = bd["items"][0] if bd["items"] and not bd["items"][0].get("other") else None
        if best and bd["best_share"] is not None and bd["best_share"] >= self.policy.hotspot_share:
            o["hotspot"] = {"dimension": bd["dimension"], "label": bd["label"], "segment": best["segment"],
                            "share": bd["best_share"]}

    async def _within(self, n: Node, o: dict, bd: dict, w: Window) -> None:
        """Drill the hotspot once more, by the node's other dimensions (e.g. a category -> the vendor within it)."""
        h = o["hotspot"]
        best = None
        for d in self._useful_dims(n, w):
            if d == bd["dimension"]:
                continue
            sub = await self.breakdown(n, d, w, ((bd["dimension"], h["segment"]),))
            if sub["best_share"] is not None and sub["segment_count"] > 1 and (best is None or sub["best_share"] > best["best_share"]):
                best = sub
        if best and best["best_share"] >= self.policy.hotspot_share:
            top = best["items"][0]
            h["within"] = {"dimension": best["dimension"], "label": best["label"], "segment": top["segment"],
                           "share": best["best_share"]}
            o["segments"].append(best)

    # -- windows ----------------------------------------------------------------------------------------------------
    async def window(self, focus_first: int, focus_last: int, baseline: str | None = None,
                     baseline_first: int | None = None, baseline_last: int | None = None,
                     scope_ids: list[str] | None = None) -> Window:
        lo, hi = await self.data_periods()
        if focus_first > focus_last:
            focus_first, focus_last = focus_last, focus_first
        if focus_first < lo or focus_last > hi:
            raise DiagnosisError(f"{self.words.periods.capitalize()} {focus_first}-{focus_last} are outside the data "
                                 f"({self.words.periods} {lo}-{hi}).")
        focus = list(range(focus_first, focus_last + 1))
        units = [s for s in (scope_ids or self.scope)]
        outside = [s for s in units if s not in self.scope]
        if outside:
            raise PermissionError(f"Outside the user's data access: {', '.join(outside)}.")
        kind = baseline or self.tree.baseline
        note = ""
        if baseline_first is not None and baseline_last is not None:
            kind = "periods"
        wd = self.words
        if kind == "peers":
            peers = [s for s in self.scope if s not in units]
            if not peers:
                raise DiagnosisError(f"A peer comparison needs at least one other {wd.unit} in the user's data access.")
            return Window(focus, focus, units, peers, "peers", words=wd)
        if kind == "periods":
            b0, b1 = sorted((int(baseline_first), int(baseline_last)))
            base = [x for x in range(max(b0, lo), min(b1, hi) + 1) if x not in focus]
            if not base:
                raise DiagnosisError(f"The baseline {wd.periods} must be in the data ({wd.periods} {lo}-{hi}) and not "
                                     "overlap the focus.")
            return Window(focus, base, units, units, "periods", words=wd)
        if kind == "previous":
            n = len(focus)
            base = list(range(max(lo, focus_first - n), focus_first))
            if base:
                if len(base) < n:
                    note = f"Only {len(base)} earlier {wd.period}(s) of data; sums are scaled to the focus length."
                return Window(focus, base, units, units, "previous", note, words=wd)
            note = (f"No earlier {wd.periods} in the data (it starts at {wd.period} {lo}), so the baseline is the rest "
                    "of the data.")
            kind = "rest"
        base = [x for x in range(lo, hi + 1) if x not in focus]
        if not base:
            raise DiagnosisError("The focus covers all the data; there is nothing to compare it with. Use a peer "
                                 "comparison or a shorter focus period.")
        return Window(focus, base, units, units, "rest", note, words=wd)

    async def comparisons(self, w: Window, start_node: str | None = None) -> list[dict]:
        """The KPI in the focus period against every baseline (previous periods, the rest of the data, peer units), so
        the agent can tell whether a move holds against more than the baseline it chose."""
        n = self.tree.node(start_node) if start_node else self.tree.root
        if n is None or n.component:
            return []
        out = []
        for kind in ("previous", "rest", "peers"):
            try:
                alt = (w if kind == w.baseline else
                       await self.window(w.focus_periods[0], w.focus_periods[-1], kind, scope_ids=w.focus_scope))
            except (DiagnosisError, PermissionError):
                continue
            if alt.baseline != kind:          # e.g. no earlier periods: "previous" fell back to "rest"
                continue
            st = await self.stats(n, alt)
            out.append({"baseline": kind, "label": alt.base_label(), "value": _r(st["value"]),
                        "baseline_value": _r(st["baseline"]), "delta": _r(st["delta"]),
                        "pct_change": _r(st["pct_change"], 2), "material": st["material"],
                        "direction": {1: "up", -1: "down", 0: "flat"}[_sign(st["delta"])] if st["material"] else "flat",
                        "used": kind == w.baseline})
        return out

    # -- extra evidence ----------------------------------------------------------------------------------------------
    async def drill(self, w: Window, node_id: str, dimension: str, filters: dict[str, str] | None = None) -> dict:
        n = self.tree.node(node_id)
        if n is None:
            raise DiagnosisError(f"No node '{node_id}' in tree '{self.tree.key}'.")
        parent = next((p for p in self.tree.root.walk() if n in p.children), None)
        target = parent if n.component else n
        src = self.tree.sources[target.source]
        if n.component:
            dimension = target.mix_dimension
        if dimension not in src.dimensions:
            raise DiagnosisError(f"'{dimension}' is not a dimension of {n.label}. Available: "
                                 + ", ".join(src.dimensions))
        bad = [d for d in (filters or {}) if d not in src.dimensions]
        if bad:
            raise DiagnosisError(f"Unknown filter dimension(s): {', '.join(bad)}. Available: {', '.join(src.dimensions)}")
        if n.component:
            mr = await self.mix_rate(target, w)
            bd = mr["mix_items" if n.component == "mix" else "rate_items"]
        else:
            bd = await self.breakdown(n, dimension, w, tuple(sorted((filters or {}).items())))
        return {"node": {"id": n.id, "label": n.label, "unit": n.unit if not n.component else target.unit},
                "breakdown": bd}

    async def trend(self, w: Window, node_id: str) -> dict:
        n = self.tree.node(node_id)
        if n is None or n.component:
            raise DiagnosisError(f"No measurable node '{node_id}' in tree '{self.tree.key}'.")
        related = [c for c in [*n.children, *n.drivers] if not c.component]
        series = {n.id: await self.per_period(n, w)}
        for c in related:
            series[c.id] = await self.per_period(c, w)
        periods = sorted(set().union(*[set(s) for s in series.values()]))
        pc = self.words.column
        cols = [pc, "side"] + [x.id for x in [n, *related]]
        fw = set(w.focus_periods)
        rows = [{pc: wk, "side": "focus" if wk in fw else "baseline",
                 **{x.id: _r(series[x.id].get(wk)) for x in [n, *related]}} for wk in periods]
        return {"node": {"id": n.id, "label": n.label, "unit": n.unit},
                "labels": {x.id: x.label for x in [n, *related]}, "columns": cols, "rows": rows}


# ---------------------------------------------------------------------------------------------------------------------
# Tables for citations
# ---------------------------------------------------------------------------------------------------------------------
STATUS_TEXT = {"focus": "focus", "root_cause": "root cause", "driver": "driver", "offset": "offsetting",
               "minor": "moved, small share", "stable": "stable", "not_checked": "not checked"}


def node_rows(result: dict) -> tuple[list[str], list[dict]]:
    cols = ["level", "driver", "relation", "value", "baseline", "change", "change_pct", "contribution",
            "share_of_parent_change", "status"]
    rows = []
    for o in result["nodes"]:
        rows.append({"level": o["depth"], "driver": o["label"], "relation": o["op"] or "top",
                     "value": o["value"], "baseline": o["baseline"], "change": o["delta"],
                     "change_pct": o["pct_change"], "contribution": o["contribution"],
                     "share_of_parent_change": _r(o["share"] * 100, 1) if o.get("share") is not None else None,
                     "status": STATUS_TEXT.get(o["status"], o["status"])})
    return cols, rows


def segment_rows(bd: dict, unit: str) -> tuple[list[str], list[dict]]:
    ratio = any("mix" in i or "weight" in i for i in bd["items"])
    cols = [bd["dimension"], "value", "baseline", "change", "contribution", "share_of_change_pct"]
    if ratio:
        cols += ["weight_pct", "baseline_weight_pct"]
    rows = []
    for i in bd["items"]:
        r = {bd["dimension"]: i["segment"], "value": i.get("value"), "baseline": i.get("baseline"),
             "change": i.get("delta"), "contribution": i.get("contribution"),
             "share_of_change_pct": _r(i["share"] * 100, 1) if i.get("share") is not None else None}
        if ratio:
            r["weight_pct"] = _r((i.get("weight") or 0) * 100, 1) if i.get("weight") is not None else None
            r["baseline_weight_pct"] = _r((i.get("baseline_weight") or 0) * 100, 1) if i.get("baseline_weight") is not None else None
        rows.append(r)
    return cols, rows
