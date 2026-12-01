"""Infographic renderer: a branded one-pager (header, headline KPI tiles, one chart, numbered takeaways, sources)
composed as SVG and rasterised to PNG (vl-convert's resvg, with bundled fonts, so it renders the same on any
server). The numbers come from the data like every other output; an AI-generated illustration may decorate the
header but never carries information."""

from __future__ import annotations

import base64
from xml.sax.saxutils import escape

from retail_insights_copilot.outputs import charts
from retail_insights_copilot.outputs.brand import Brand
from retail_insights_copilot.outputs.text import plain, today_label

FONT = charts.FONT


def wrap(text: str, size: float, width: float, bold: bool = False) -> list[str]:
    """Greedy word wrap by estimated glyph width (Liberation Sans averages ~0.52em, bold ~0.57em)."""
    per = size * (0.57 if bold else 0.52)
    max_chars = max(8, int(width / per))
    lines, line = [], ""
    for word in plain(text).split():
        cand = f"{line} {word}".strip()
        if len(cand) <= max_chars:
            line = cand
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _t(x: float, y: float, text: str, size: float, color: str, weight: int = 400, anchor: str = "start") -> str:
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-family="{FONT}" font-size="{size}" font-weight="{weight}" '
            f'fill="{color}" text-anchor="{anchor}">{escape(text)}</text>')


def _img(png: bytes, x: float, y: float, w: float, h: float, clip: str = "") -> str:
    """A PNG placed in a box: a clipped illustration fills it (slice); a chart is fitted whole (meet)."""
    data = base64.b64encode(png).decode()
    c = f' clip-path="url(#{clip})"' if clip else ""
    fit = "slice" if clip else "meet"
    return (f'<image x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" preserveAspectRatio="xMidYMid {fit}"'
            f'{c} href="data:image/png;base64,{data}"/>')


def render(g: dict, b: Brand) -> tuple[bytes, dict]:
    """g: resolved {title, subtitle, kpis, chart (resolved block|None), takeaways, image_png, orientation,
    footnote, sources}."""
    import vl_convert as vlc

    portrait = g.get("orientation", "portrait") == "portrait"
    W = 1080 if portrait else 1600
    pad = 64
    inner = W - 2 * pad
    el: list[str] = []
    defs: list[str] = []

    # header band
    has_img = bool(g.get("image_png"))
    text_w = inner - (300 if has_img else 0)
    title_lines = wrap(g["title"], 54, text_w, bold=True)[:3]
    sub_lines = wrap(g.get("subtitle", ""), 26, text_w)[:3]
    text_h = pad + 50 + len(title_lines) * 62 + 6 + len(sub_lines) * 36 + 24 + 20 + 40
    header_h = max(text_h, 320 if has_img else 0)
    el.append(f'<rect x="0" y="0" width="{W}" height="{header_h}" fill="{b.primary}"/>')
    y = pad + 50
    for ln in title_lines:
        el.append(_t(pad, y, ln, 54, "#ffffff", 700))
        y += 62
    y += 6
    for ln in sub_lines:
        el.append(_t(pad, y, ln, 26, "#dbe3ec"))
        y += 36
    el.append(_t(pad, y + 24, " · ".join(x for x in (b.name, today_label()) if x), 20, "#b9c6d4"))
    if has_img:
        size = header_h - 2 * 44
        defs.append(f'<clipPath id="hero"><rect x="{W - pad - size}" y="44" width="{size}" height="{size}" rx="28"/></clipPath>')
        el.append(_img(g["image_png"], W - pad - size, 44, size, size, "hero"))
    el.append(f'<rect x="0" y="{header_h}" width="{W}" height="8" fill="{b.accent}"/>')
    y = header_h + 8 + 48

    # KPI tiles
    kpis = g.get("kpis") or []
    if kpis:
        gap = 24
        cols = len(kpis) if (not portrait or len(kpis) <= 2) else 2
        tw = (inner - gap * (cols - 1)) / cols
        th = 190
        for i, k in enumerate(kpis):
            cx = pad + (i % cols) * (tw + gap)
            cy = y + (i // cols) * (th + gap)
            tone = b.tone(k.get("status", "neutral"))
            el.append(f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{tw:.1f}" height="{th}" rx="18" fill="{b.surface}"/>')
            el.append(f'<rect x="{cx:.1f}" y="{cy + 28:.1f}" width="8" height="{th - 56}" rx="4" fill="{tone}"/>')
            vs = min(62, max(30, (tw - 64) / (max(1, len(k["value"])) * 0.6)))      # fit the tile
            el.append(_t(cx + 36, cy + 84, k["value"], round(vs), tone, 700))
            for j, ln in enumerate(wrap(k["label"], 22, tw - 60)[:2]):
                el.append(_t(cx + 36, cy + 122 + j * 27, ln, 22, b.ink, 600))
            if k.get("delta"):
                el.append(_t(cx + 36, cy + th - 22, k["delta"][:44], 19, b.muted))
        y += ((len(kpis) - 1) // cols + 1) * (th + gap) + 24

    # chart
    chart = g.get("chart")
    if chart:
        if chart.get("title"):
            for ln in wrap(chart["title"], 28, inner, bold=True)[:2]:
                el.append(_t(pad, y + 10, ln, 28, b.ink, 700))
                y += 38
            y += 8
        ch_h = 460 if portrait else 420
        png = charts.png(chart["vega"], b, width=int(inner) - 40, height=ch_h - 60, scale=2, large=True)
        el.append(f'<rect x="{pad}" y="{y:.1f}" width="{inner}" height="{ch_h}" rx="18" fill="#ffffff" stroke="#ecebe7"/>')
        el.append(_img(png, pad + 12, y + 12, inner - 24, ch_h - 24))
        y += ch_h + 20
        if chart.get("caption"):
            for ln in wrap(chart["caption"], 21, inner)[:2]:
                el.append(_t(pad, y + 8, ln, 21, b.muted))
                y += 30
        y += 24

    # takeaways
    takeaways = g.get("takeaways") or []
    if takeaways:
        el.append(_t(pad, y + 14, "Key takeaways", 30, b.primary, 700))
        y += 54
        for i, t in enumerate(takeaways, 1):
            lines = wrap(t, 24, inner - 80)[:4]
            el.append(f'<circle cx="{pad + 22}" cy="{y + 2}" r="22" fill="{b.accent}"/>')
            el.append(_t(pad + 22, y + 11, str(i), 24, "#ffffff", 700, "middle"))
            for j, ln in enumerate(lines):
                el.append(_t(pad + 62, y + 10 + j * 32, ln, 24, b.ink))
            y += max(56, len(lines) * 32 + 22)
        y += 10

    # footer
    foot = [g.get("footnote", "")] + [f"[{s['id']}] {s['title']}" for s in g.get("sources") or []]
    lines = []
    for f in [x for x in foot if x]:
        lines += wrap(f, 17, inner)[:2]
    lines = lines[:6]
    footer_h = 40 + 24 * len(lines) + 20
    el.append(f'<rect x="0" y="{y:.1f}" width="{W}" height="{footer_h}" fill="{b.surface}"/>')
    fy = y + 36
    if lines:
        el.append(_t(pad, fy, "Sources", 17, b.ink, 700))
        fy += 4
    for ln in lines:
        fy += 24
        el.append(_t(pad, fy, ln, 17, b.muted))
    H = int(max(y + footer_h, 900 if not portrait else 1350))
    if H > y + footer_h:   # stretch the footer band to the bottom
        el.append(f'<rect x="0" y="{y + footer_h:.1f}" width="{W}" height="{H - y - footer_h:.1f}" fill="{b.surface}"/>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{W}" '
           f'height="{H}" viewBox="0 0 {W} {H}"><defs>{"".join(defs)}</defs>'
           f'<rect width="{W}" height="{H}" fill="#ffffff"/>{"".join(el)}</svg>')
    return vlc.svg_to_png(svg, scale=1.0), {"width": W, "height": H}
