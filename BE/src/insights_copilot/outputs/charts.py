"""Charts for generated files: Vega-Lite rendered headless to PNG / SVG (vl-convert, no browser), themed with the
brand. Two kinds of chart blocks:
  * reuse (chart_id): the Vega-Lite spec the user saw, with its data names replaced by the real rows
  * new (chart + x + y): a simple declarative chart, compiled here to Vega-Lite (and natively by the PPTX and
    XLSX renderers, so the chart stays editable in Office)
"""

from __future__ import annotations

import copy
import re
from typing import Any

from insights_copilot.outputs.brand import Brand
from insights_copilot.usecase import usecase

ACRONYMS = {"id", "kpi", "yoy", "ly", "pct"}   # platform-wide; the pack adds its own (ui.acronyms)
FONT = "Liberation Sans"          # bundled with vl-convert: renders the same on every server


def humanize(col: str) -> str:
    words = re.sub(r"[_\s]+", " ", col).strip().split(" ")
    caps = ACRONYMS | usecase().acronyms
    out = [w.upper() if w.lower() in caps else w for w in words]
    text = " ".join(out)
    return text[:1].upper() + text[1:] if text else col


def theme(b: Brand, large: bool = False) -> dict:
    fs = 1.25 if large else 1.0
    return {
        "background": "#ffffff", "font": FONT, "padding": {"left": 6, "right": 14, "top": 8, "bottom": 6},
        "view": {"stroke": None}, "range": {"category": list(b.series)},
        "mark": {"color": b.series[0]},
        "axis": {"labelColor": b.muted, "titleColor": b.ink, "labelFontSize": 11 * fs, "titleFontSize": 12 * fs,
                 "titleFontWeight": 500, "gridColor": "#ecebe7", "domainColor": "#d9d7d0", "tickColor": "#d9d7d0",
                 "labelPadding": 6, "titlePadding": 10},
        "axisX": {"grid": False, "labelAngle": 0, "labelOverlap": "greedy", "labelLimit": 160},
        "axisY": {"domain": False, "ticks": False, "labelLimit": 220},
        "axisQuantitative": {"tickCount": 6},
        "legend": {"labelColor": b.ink, "titleColor": b.muted, "labelFontSize": 11.5 * fs, "titleFontSize": 11.5 * fs,
                   "orient": "top"},
        "title": {"color": b.ink, "fontSize": 15 * fs, "fontWeight": 600, "anchor": "start", "offset": 10},
        "line": {"strokeWidth": 2.5}, "point": {"size": 50, "filled": True},
        "bar": {"cornerRadiusEnd": 3}, "rule": {"color": b.muted, "strokeWidth": 1.5},
        "scale": {"bandPaddingInner": 0.35, "bandPaddingOuter": 0.2},
        "text": {"color": b.ink, "fontSize": 11 * fs},
    }


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def declarative_spec(kind: str, x: str, ys: list[str], series: str, rows: list[dict], labels: dict[str, str],
                     title: str = "") -> dict:
    """bar (horizontal) | column | line | area | pie | donut over rows -> Vega-Lite with inline values."""
    lab = lambda c: labels.get(c) or humanize(c)
    values = [{k: r.get(k) for k in {x, series, *ys} if k} for r in rows]
    spec: dict[str, Any] = {"data": {"values": values}}
    if title:
        spec["title"] = title
    if kind in ("pie", "donut"):
        spec["mark"] = {"type": "arc", "innerRadius": 70 if kind == "donut" else 0, "stroke": "#ffffff"}
        spec["encoding"] = {"theta": {"field": ys[0], "type": "quantitative"},
                            "color": {"field": x, "type": "nominal", "title": lab(x)},
                            "tooltip": [{"field": x}, {"field": ys[0]}]}
        return spec
    xtype = "ordinal" if rows and _is_num(rows[0].get(x)) or re.search(r"week|month|period|date|day|year|quarter", x, re.IGNORECASE) \
        else "nominal"
    if len(ys) > 1:
        spec["transform"] = [{"fold": ys, "as": ["measure", "value"]},
                             {"calculate": " : ".join(f"datum.measure === '{y}' ? '{lab(y)}'" for y in ys) + " : datum.measure",
                              "as": "Measure"}]
        yenc = {"field": "value", "type": "quantitative", "title": None}
        color = {"field": "Measure", "type": "nominal", "title": None}
    else:
        yenc = {"field": ys[0], "type": "quantitative", "title": lab(ys[0])}
        color = {"field": series, "type": "nominal", "title": lab(series)} if series else None
    xenc = {"field": x, "type": xtype, "title": lab(x)}
    if kind == "bar":                         # horizontal ranking
        spec["mark"] = {"type": "bar"}
        enc = {"y": {**xenc, "sort": "-x" if not color else None}, "x": yenc}
    elif kind == "column":
        spec["mark"] = {"type": "bar"}
        enc = {"x": xenc, "y": yenc}
        if color:
            enc["xOffset"] = {"field": color["field"]}
    elif kind == "area":
        spec["mark"] = {"type": "area", "opacity": 0.85, "line": True}
        enc = {"x": xenc, "y": {**yenc, "stack": True if color else None}}
    else:
        spec["mark"] = {"type": "line", "point": True}
        enc = {"x": xenc, "y": yenc}
    if color:
        enc["color"] = color
    spec["encoding"] = enc
    return spec


def inline_data(spec: dict, rows_by_name: dict[str, list[dict]]) -> dict:
    """Replace data references by name with the rows (a reused chart from the conversation)."""
    s = copy.deepcopy(spec)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            d = node.get("data")
            if isinstance(d, dict) and isinstance(d.get("name"), str) and d["name"] in rows_by_name:
                node["data"] = {"values": rows_by_name[d["name"]]}
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(s)
    return s


def _sized(spec: dict, width: int, height: int) -> dict:
    s = {k: v for k, v in spec.items() if k not in ("$schema", "config", "autosize")}
    composite = any(k in s for k in ("facet", "repeat", "concat", "hconcat", "vconcat"))
    if not composite:
        s["width"], s["height"] = width, height
    elif "facet" in s or "repeat" in s:
        cols = s.get("columns") or 1
        inner = s.get("spec") if isinstance(s.get("spec"), dict) else None
        if inner is not None:
            inner = {**inner, "width": max(160, width // max(1, cols) - 40), "height": max(120, height // 2)}
            s["spec"] = inner
    return s


def png(spec: dict, b: Brand, width: int = 860, height: int = 380, scale: float = 2.0, large: bool = False) -> bytes:
    import vl_convert as vlc

    s = {**_sized(spec, width, height), "config": theme(b, large)}
    return vlc.vegalite_to_png(s, scale=scale)
