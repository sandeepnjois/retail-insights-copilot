"""PPTX renderer (python-pptx), 16:9. New charts are native PowerPoint charts (editable, restylable); charts reused
from the conversation are images of exactly what the user saw. Every content slide names its sources in the
footer, and speaker notes carry the narrative."""

from __future__ import annotations

import io

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

from retail_insights_copilot.outputs import charts
from retail_insights_copilot.outputs.brand import Brand, rgb
from retail_insights_copilot.outputs.text import fmt, is_number, plain, runs, today_label

W, H = 13.333, 7.5
M = 0.6                     # side margin
TOP, BOTTOM = 1.45, 6.85    # content area
NATIVE = {"bar": XL_CHART_TYPE.BAR_CLUSTERED, "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
          "line": XL_CHART_TYPE.LINE_MARKERS, "area": XL_CHART_TYPE.AREA, "pie": XL_CHART_TYPE.PIE,
          "donut": XL_CHART_TYPE.DOUGHNUT}
LIGHT = {"info": "#EAF2FC", "good": "#E6F4EE", "warn": "#FDF3E1", "bad": "#FBEAEA"}


def _rgb(h: str) -> RGBColor:
    return RGBColor(*rgb(h))


class Box:
    def __init__(self, x: float, y: float, w: float, h: float):
        self.x, self.y, self.w, self.h = x, y, w, h

    def args(self):
        return Inches(self.x), Inches(self.y), Inches(self.w), Inches(self.h)


class PptxRenderer:
    def __init__(self, b: Brand):
        self.b = b
        self.prs = Presentation(str(b.pptx_template)) if b.pptx_template else Presentation()
        if not b.pptx_template:
            self.prs.slide_width, self.prs.slide_height = Inches(W), Inches(H)
        layouts = self.prs.slide_layouts
        self.blank = next((lay for lay in layouts if lay.name.lower() == "blank"), layouts[len(layouts) - 1])
        if not b.pptx_template:     # the default template's other layouts carry media Keynote can't import
            for lay in [lay for lay in layouts if lay is not self.blank]:
                layouts.remove(lay)
        self.n = 0

    # -- primitives -----------------------------------------------------------------------------
    def slide(self):
        s = self.prs.slides.add_slide(self.blank)
        for ph in list(s.placeholders):
            ph._element.getparent().remove(ph._element)
        self.n += 1
        return s

    def rect(self, s, box: Box, fill: str, shape=MSO_SHAPE.RECTANGLE):
        r = s.shapes.add_shape(shape, *box.args())
        r.fill.solid()
        r.fill.fore_color.rgb = _rgb(fill)
        r.line.fill.background()
        r.shadow.inherit = False
        return r

    def text(self, s, box: Box, text: str | list[str], size: float, color: str | None = None, bold: bool = False,
             align=PP_ALIGN.LEFT, bullets: bool = False, numbered: bool = False, anchor=MSO_ANCHOR.TOP):
        tb = s.shapes.add_textbox(*box.args())
        tf = tb.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        tf.margin_left = tf.margin_right = Inches(0.05)
        items = text if isinstance(text, list) else [text]
        for i, item in enumerate(items):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = align
            if bullets or numbered:
                prefix = f"{i + 1}.  " if numbered else "•  "
                r0 = p.add_run()
                r0.text = prefix
                r0.font.size, r0.font.color.rgb = Pt(size), _rgb(self.b.accent)
                p.space_after = Pt(size * 0.6)
            for t, bo, it in runs(item):
                r = p.add_run()
                r.text = t
                r.font.size, r.font.bold, r.font.italic, r.font.name = Pt(size), bold or bo, it, self.b.font
                r.font.color.rgb = _rgb(color or self.b.ink)
        return tb

    def footer(self, s, sources: list[dict], note: str = "") -> None:
        src = "; ".join(f"[{x['id']}] {x['title']}" for x in sources)
        line = " · ".join(x for x in (f"Sources: {src}" if src else "", note) if x)
        if line:
            self.text(s, Box(M, 6.95, W - 2 * M - 2.8, 0.4), line[:260], 9, self.b.muted)
        self.text(s, Box(W - M - 2.6, 6.95, 2.6, 0.4), f"{self.b.name}   {self.n}".strip(), 9, self.b.muted,
                  align=PP_ALIGN.RIGHT)

    def title_bar(self, s, title: str, subtitle: str = "") -> None:
        self.rect(s, Box(M, 0.42, 0.12, 0.62), self.b.accent)
        self.text(s, Box(M + 0.25, 0.32, W - 2 * M - 0.25, 0.75), title, 28 if len(title) < 60 else 22,
                  self.b.primary, bold=True, anchor=MSO_ANCHOR.MIDDLE)
        if subtitle:
            self.text(s, Box(M + 0.25, 0.98, W - 2 * M - 0.25, 0.4), subtitle, 14, self.b.muted)

    # -- blocks ---------------------------------------------------------------------------------
    def _text_size(self, chars: int, box: Box) -> float:
        area = box.w * box.h
        for size in (20, 18, 16, 14, 12):
            if chars * (size / 72) ** 2 * 0.75 <= area * 0.55:
                return size
        return 11

    def block(self, s, blk: dict, box: Box) -> str:
        t = blk["type"]
        note = ""
        if t in ("table", "chart", "image") and blk.get("title"):
            self.text(s, Box(box.x, box.y, box.w, 0.4), blk["title"], 14, self.b.ink, bold=True)
            box = Box(box.x, box.y + 0.45, box.w, box.h - 0.45)
        if t in ("table", "chart", "image") and blk.get("caption"):
            box = Box(box.x, box.y, box.w, box.h - 0.4)
            self.text(s, Box(box.x, box.y + box.h + 0.02, box.w, 0.38), blk["caption"], 12, self.b.muted)
        if t == "heading":
            self.text(s, box, blk["text"], 22, self.b.primary, bold=True)
        elif t == "paragraph":
            self.text(s, box, blk["text"], self._text_size(len(plain(blk["text"])), box))
        elif t == "bullets":
            n = sum(len(plain(x)) + 20 for x in blk["items"])
            self.text(s, box, blk["items"], self._text_size(n, box), bullets=not blk.get("numbered"),
                      numbered=bool(blk.get("numbered")))
        elif t == "callout":
            self.rect(s, box, LIGHT.get(blk.get("tone", "info"), LIGHT["info"]), MSO_SHAPE.ROUNDED_RECTANGLE)
            self.text(s, Box(box.x + 0.2, box.y + 0.12, box.w - 0.4, box.h - 0.24), blk["text"],
                      self._text_size(len(plain(blk["text"])), box), anchor=MSO_ANCHOR.MIDDLE)
        elif t == "kpis":
            self.kpis(s, blk["kpis"], box)
        elif t == "table":
            note = self.table(s, blk, box)
        elif t == "chart":
            self.chart(s, blk, box)
        elif t == "image" and blk.get("png"):
            self.picture(s, blk["png"], box)
        return note

    def kpis(self, s, items: list[dict], box: Box) -> None:
        gap = 0.25
        w = (box.w - gap * (len(items) - 1)) / len(items)
        for i, k in enumerate(items):
            b = Box(box.x + i * (w + gap), box.y, w, box.h)
            self.rect(s, b, self.b.surface, MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.08
            tone = self.b.tone(k.get("status", "neutral"))
            self.rect(s, Box(b.x, b.y + 0.2, 0.07, b.h - 0.4), tone)
            vs = min(30, max(16, (b.w - 0.4) * 72 / (max(1, len(k["value"])) * 0.62)))   # fit the tile
            self.text(s, Box(b.x + 0.25, b.y + 0.1, b.w - 0.4, 0.75), k["value"], round(vs),
                      tone, bold=True, anchor=MSO_ANCHOR.MIDDLE)
            self.text(s, Box(b.x + 0.25, b.y + 0.82, b.w - 0.4, 0.4), k["label"], 13, self.b.ink)
            extra = " · ".join(x for x in (k.get("delta"), k.get("note")) if x)
            if extra and b.h > 1.3:
                self.text(s, Box(b.x + 0.25, b.y + 1.17, b.w - 0.4, b.h - 1.2), extra, 11, self.b.muted)

    def table(self, s, blk: dict, box: Box) -> str:
        cols = blk["columns"]
        fit = max(2, int((box.h - 0.4) / 0.34))
        rows = blk["rows"][:fit]
        shape = s.shapes.add_table(len(rows) + 1, len(cols), *box.args())
        tbl = shape.table
        size = 12 if len(cols) <= 5 else 10
        for j, (_, label) in enumerate(cols):
            c = tbl.cell(0, j)
            c.fill.solid()
            c.fill.fore_color.rgb = _rgb(self.b.primary)
            c.text = label
            p = c.text_frame.paragraphs[0]
            p.runs[0].font.size, p.runs[0].font.bold, p.runs[0].font.name = Pt(size), True, self.b.font
            p.runs[0].font.color.rgb = _rgb("#ffffff")
        for i, r in enumerate(rows, 1):
            for j, (k, _) in enumerate(cols):
                c = tbl.cell(i, j)
                c.fill.solid()
                c.fill.fore_color.rgb = _rgb("#ffffff" if i % 2 else self.b.surface)
                c.text = fmt(r.get(k))
                p = c.text_frame.paragraphs[0]
                p.runs[0].font.size, p.runs[0].font.name = Pt(size), self.b.font
                p.runs[0].font.color.rgb = _rgb(self.b.ink)
                if is_number(r.get(k)):
                    p.alignment = PP_ALIGN.RIGHT
        for row in tbl.rows:
            row.height = Emu(int(Inches(0.34)))
        total = blk["total_rows"]
        return f"table shows {len(rows)} of {total} rows" if total > len(rows) else ""

    def picture(self, s, png: bytes, box: Box) -> None:
        pic = s.shapes.add_picture(io.BytesIO(png), Inches(box.x), Inches(box.y))
        ratio = pic.height / pic.width
        w = min(box.w, box.h / ratio)
        pic.width, pic.height = Inches(w), Inches(w * ratio)
        pic.left = Inches(box.x + (box.w - w) / 2)

    def chart(self, s, blk: dict, box: Box) -> None:
        nat = blk.get("native")
        if not nat or len(nat["rows"]) > 60:
            png = charts.png(blk["vega"], self.b, width=int(box.w * 96), height=int(box.h * 96 * 0.92), large=True)
            self.picture(s, png, box)
            return
        x, ys, series, rows, labels = nat["x"], nat["y"], nat["series"], nat["rows"], nat["labels"]
        data = CategoryChartData()
        if series:
            cats = list(dict.fromkeys(r.get(x) for r in rows))
            names = list(dict.fromkeys(r.get(series) for r in rows))[:8]
            data.categories = [fmt(c) for c in cats]
            for nm in names:
                by = {r.get(x): r.get(ys[0]) for r in rows if r.get(series) == nm}
                data.add_series(fmt(nm), [by.get(c) if is_number(by.get(c)) else None for c in cats])
        else:
            data.categories = [fmt(r.get(x)) for r in rows]
            for y in ys:
                data.add_series(labels.get(y, y), [r.get(y) if is_number(r.get(y)) else None for r in rows])
        gf = s.shapes.add_chart(NATIVE[nat["kind"]], *box.args(), data)
        ch = gf.chart
        ch.font.size, ch.font.name = Pt(12), self.b.font
        multi = series or len(ys) > 1
        ch.has_legend = bool(multi) or nat["kind"] in ("pie", "donut")
        if ch.has_legend:
            ch.legend.position = XL_LEGEND_POSITION.TOP if nat["kind"] not in ("pie", "donut") else XL_LEGEND_POSITION.RIGHT
            ch.legend.include_in_layout = False
        plot = ch.plots[0]
        if nat["kind"] in ("pie", "donut"):
            plot.has_data_labels = True
            plot.data_labels.show_percentage, plot.data_labels.show_value = True, False
            plot.data_labels.number_format, plot.data_labels.number_format_is_linked = "0%", False
            for i, pt in enumerate(plot.series[0].points):
                pt.format.fill.solid()
                pt.format.fill.fore_color.rgb = _rgb(self.b.series[i % len(self.b.series)])
            return
        for i, ser in enumerate(plot.series):
            color = _rgb(self.b.series[i % len(self.b.series)])
            if nat["kind"] == "line":
                ser.format.line.color.rgb = color
                ser.format.line.width = Pt(2.5)
                ser.smooth = False
                ser.marker.format.fill.solid()
                ser.marker.format.fill.fore_color.rgb = color
            else:
                ser.format.fill.solid()
                ser.format.fill.fore_color.rgb = color
        if nat["kind"] in ("bar", "column"):
            plot.gap_width = 60
        if nat["kind"] == "bar":
            ch.category_axis.reverse_order = True
        va = ch.value_axis
        va.has_major_gridlines = True
        va.major_gridlines.format.line.color.rgb = _rgb("#e6e4de")
        va.format.line.fill.background()
        va.tick_labels.font.size = Pt(11)
        ch.category_axis.tick_labels.font.size = Pt(11)
        ch.category_axis.format.line.color.rgb = _rgb("#d9d7d0")

    # -- slides ---------------------------------------------------------------------------------
    def cover(self, title: str, subtitle: str, closing: bool = False) -> None:
        s = self.slide()
        self.rect(s, Box(0, 0, W, H), self.b.primary)
        self.rect(s, Box(M, 3.0, 1.2, 0.08), self.b.accent)
        if self.b.logo and not closing:
            s.shapes.add_picture(str(self.b.logo), Inches(M), Inches(0.5), height=Inches(0.6))
        self.text(s, Box(M, 3.2, W - 2 * M, 1.5), title, 40 if len(title) < 50 else 32, "#ffffff", bold=True)
        if subtitle:
            self.text(s, Box(M, 4.7, W - 2 * M, 1.0), subtitle, 20, "#dfe6ee")
        self.text(s, Box(M, 6.5, W - 2 * M, 0.5), " · ".join(x for x in (self.b.name, today_label()) if x), 13, "#c9d3de")

    def section(self, title: str, subtitle: str) -> None:
        s = self.slide()
        self.rect(s, Box(0, 0, W, H), self.b.surface)
        self.rect(s, Box(M, 3.05, 0.14, 1.1), self.b.accent)
        self.text(s, Box(M + 0.35, 2.9, W - 2 * M, 1.0), title, 36, self.b.primary, bold=True)
        if subtitle:
            self.text(s, Box(M + 0.35, 3.85, W - 2 * M, 0.8), subtitle, 18, self.b.muted)

    def content(self, slide: dict, two_column: bool) -> None:
        s = self.slide()
        self.title_bar(s, slide.get("title", ""), slide.get("subtitle", ""))
        top = TOP + (0.15 if slide.get("subtitle") else 0)
        blocks = slide["blocks"]
        kpis = [b for b in blocks if b["type"] == "kpis"]
        rest = [b for b in blocks if b["type"] != "kpis"]
        notes = []
        y = top
        if kpis:
            h = 1.55 if rest else 2.2
            for k in kpis:
                self.block(s, k, Box(M, y, W - 2 * M, h))
                y += h + 0.3
        area = Box(M, y, W - 2 * M, BOTTOM - y)
        textual = {"paragraph", "bullets", "callout", "heading"}
        if len(rest) == 1:
            notes.append(self.block(s, rest[0], area))
        elif len(rest) == 2 or (two_column and len(rest) >= 2):
            first_text = rest[0]["type"] in textual
            ratio = 0.4 if first_text and rest[1]["type"] not in textual else 0.5
            lw = area.w * ratio - 0.15
            notes.append(self.block(s, rest[0], Box(area.x, area.y, lw, area.h)))
            right = rest[1:]
            rh = (area.h - 0.2 * (len(right) - 1)) / len(right)
            for i, blk in enumerate(right):
                notes.append(self.block(s, blk, Box(area.x + lw + 0.3, area.y + i * (rh + 0.2), area.w - lw - 0.3, rh)))
        elif len(rest) >= 3:
            lw = area.w * 0.45
            notes.append(self.block(s, rest[0], Box(area.x, area.y, lw, area.h)))
            rh = (area.h - 0.2) / 2
            for i, blk in enumerate(rest[1:3]):
                notes.append(self.block(s, blk, Box(area.x + lw + 0.3, area.y + i * (rh + 0.2), area.w - lw - 0.3, rh)))
        self.footer(s, slide.get("sources") or [], "; ".join(n for n in notes if n))
        if slide.get("notes"):
            s.notes_slide.notes_text_frame.text = plain(slide["notes"])

    def bytes(self) -> bytes:
        buf = io.BytesIO()
        self.prs.save(buf)
        return buf.getvalue()


def render(deck: dict, b: Brand) -> tuple[bytes, dict]:
    """deck: resolved {title, subtitle, slides: [{layout, title, subtitle, blocks, notes, sources}]}."""
    r = PptxRenderer(b)
    for sl in deck["slides"]:
        lay = sl.get("layout", "content")
        if lay == "title" or (lay == "closing" and not sl["blocks"]):
            r.cover(sl.get("title") or deck["title"], sl.get("subtitle") or (deck.get("subtitle") if lay == "title" else ""),
                    closing=lay == "closing")
        elif lay == "section":
            r.section(sl.get("title", ""), sl.get("subtitle", ""))
        else:
            r.content(sl, two_column=lay == "two_column")
    return r.bytes(), {"slides": r.n}
