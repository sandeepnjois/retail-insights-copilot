"""PDF renderer (reportlab, pure Python): the same resolved document as the DOCX renderer, laid out for print."""

from __future__ import annotations

import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (Image, KeepTogether, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer,
                                Table, TableStyle)

from retail_insights_copilot.outputs import charts
from retail_insights_copilot.outputs.brand import Brand
from retail_insights_copilot.outputs.text import fmt, is_number, runs, today_label

LIGHT = {"info": "#EAF2FC", "good": "#E6F4EE", "warn": "#FDF3E1", "bad": "#FBEAEA"}


def markup(text: str) -> str:
    out = []
    for t, b, i in runs(text):
        t = escape(t)
        out.append(f"<b>{t}</b>" if b else f"<i>{t}</i>" if i else t)
    return "".join(out)


class PdfRenderer:
    def __init__(self, b: Brand):
        self.b = b
        base = getSampleStyleSheet()
        font, bold = "Helvetica", "Helvetica-Bold"
        c = colors.HexColor
        self.s = {
            "title": ParagraphStyle("t", parent=base["Title"], fontName=bold, fontSize=24, leading=29,
                                    textColor=c(b.primary), alignment=0, spaceAfter=6),
            "subtitle": ParagraphStyle("st", parent=base["Normal"], fontName=font, fontSize=13, leading=17,
                                       textColor=c(b.muted), spaceAfter=4),
            "meta": ParagraphStyle("m", parent=base["Normal"], fontName=font, fontSize=9, textColor=c(b.muted),
                                   spaceAfter=18),
            "h1": ParagraphStyle("h1", parent=base["Heading1"], fontName=bold, fontSize=15, leading=19,
                                 textColor=c(b.primary), spaceBefore=12, spaceAfter=6),
            "h2": ParagraphStyle("h2", parent=base["Heading2"], fontName=bold, fontSize=12.5, leading=16,
                                 textColor=c(b.primary), spaceBefore=8, spaceAfter=4),
            "h3": ParagraphStyle("h3", parent=base["Heading3"], fontName=bold, fontSize=11, leading=14,
                                 textColor=c(b.ink), spaceBefore=6, spaceAfter=3),
            "body": ParagraphStyle("b", parent=base["Normal"], fontName=font, fontSize=10, leading=14.5,
                                   textColor=c(b.ink), spaceAfter=6),
            "small": ParagraphStyle("s", parent=base["Normal"], fontName=font, fontSize=8.5, leading=11,
                                    textColor=c(b.muted), spaceAfter=10),
            "cell": ParagraphStyle("c", parent=base["Normal"], fontName=font, fontSize=8.5, leading=10.5),
            "cellr": ParagraphStyle("cr", parent=base["Normal"], fontName=font, fontSize=8.5, leading=10.5,
                                    alignment=TA_RIGHT),
            "head": ParagraphStyle("hd", parent=base["Normal"], fontName=bold, fontSize=8.5, leading=10.5,
                                   textColor=colors.white),
            "blocktitle": ParagraphStyle("bt", parent=base["Normal"], fontName=bold, fontSize=10.5, leading=13,
                                         textColor=c(b.ink), spaceAfter=4, spaceBefore=4),
        }
        self.flow: list = []
        self.width = letter[0] - 1.6 * inch

    def p(self, text: str, style: str = "body") -> None:
        self.flow.append(Paragraph(markup(text), self.s[style]))

    def table(self, blk: dict) -> None:
        cols, rows = blk["columns"], blk["rows"]
        data = [[Paragraph(escape(label), self.s["head"]) for _, label in cols]]
        for r in rows:
            data.append([Paragraph(escape(fmt(r.get(k))), self.s["cellr" if is_number(r.get(k)) else "cell"])
                         for k, _ in cols])
        t = Table(data, repeatRows=1, colWidths=[self.width / len(cols)] * len(cols))
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(self.b.primary)),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor(self.b.surface)]),
            ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d9d7d0")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        head = [Paragraph(markup(blk["title"]), self.s["blocktitle"])] if blk.get("title") else []
        self.flow.append(KeepTogether([*head, t]) if len(rows) < 15 else t)
        note = f"Showing {len(rows)} of {blk['total_rows']} rows." if blk["total_rows"] > len(rows) else ""
        cap = " ".join(x for x in (blk.get("caption"), note) if x)
        self.flow.append(Paragraph(markup(cap), self.s["small"]) if cap else Spacer(1, 10))

    def image_bytes(self, png: bytes, max_w: float, title: str = "", caption: str = "") -> None:
        img = Image(io.BytesIO(png))
        ratio = img.imageHeight / img.imageWidth
        img.drawWidth = max_w
        img.drawHeight = max_w * ratio
        parts = [Paragraph(markup(title), self.s["blocktitle"])] if title else []
        parts.append(img)
        if caption:
            parts.append(Paragraph(markup(caption), self.s["small"]))
        else:
            parts.append(Spacer(1, 10))
        self.flow.append(KeepTogether(parts))

    def kpis(self, items: list[dict]) -> None:
        cells = []
        for k in items:
            tone = colors.HexColor(self.b.tone(k.get("status", "neutral")))
            v = ParagraphStyle("kv", fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=tone)
            parts = [Paragraph(escape(k["value"]), v), Paragraph(markup(k["label"]), self.s["cell"])]
            if k.get("delta"):
                parts.append(Paragraph(escape(k["delta"]), ParagraphStyle("kd", parent=self.s["cell"], textColor=tone)))
            cells.append(parts)
        t = Table([cells], colWidths=[self.width / len(items)] * len(items))
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(self.b.surface)),
                               ("LINEAFTER", (0, 0), (-2, -1), 2, colors.white), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                               ("LEFTPADDING", (0, 0), (-1, -1), 10)]))
        self.flow += [t, Spacer(1, 12)]

    def callout(self, text: str, tone: str) -> None:
        t = Table([[Paragraph(markup(text), self.s["body"])]], colWidths=[self.width])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(LIGHT.get(tone, LIGHT["info"]))),
                               ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 8),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                               ("LINEBEFORE", (0, 0), (0, -1), 3, colors.HexColor(self.b.tone(
                                   {"info": "neutral"}.get(tone, tone))))]))
        self.flow += [t, Spacer(1, 10)]

    def block(self, blk: dict) -> None:
        t = blk["type"]
        if t == "heading":
            self.p(blk["text"], f"h{max(1, min(3, blk.get('level', 2)))}")
        elif t == "paragraph":
            self.p(blk["text"])
        elif t == "bullets":
            items = [ListItem(Paragraph(markup(x), self.s["body"]), leftIndent=12) for x in blk["items"]]
            self.flow.append(ListFlowable(items, bulletType="1" if blk.get("numbered") else "bullet",
                                          start="1" if blk.get("numbered") else None, leftIndent=14,
                                          bulletFontSize=8 if not blk.get("numbered") else 10))
        elif t == "callout":
            self.callout(blk["text"], blk.get("tone", "info"))
        elif t == "table":
            self.table(blk)
        elif t == "chart":
            self.image_bytes(charts.png(blk["vega"], self.b, width=700, height=320), self.width,
                             blk.get("title") or "", blk.get("caption") or "")
        elif t == "kpis":
            self.kpis(blk["kpis"])
        elif t == "image" and blk.get("png"):
            self.image_bytes(blk["png"], min(self.width, 4.5 * inch), blk.get("title") or "", blk.get("caption") or "")


def render(doc: dict, b: Brand) -> tuple[bytes, dict]:
    r = PdfRenderer(b)
    r.p(doc["title"], "title")
    if doc.get("subtitle"):
        r.p(doc["subtitle"], "subtitle")
    r.p(" · ".join(x for x in (b.name, today_label()) if x), "meta")
    if doc.get("summary"):
        r.p("Summary", "h1")
        r.p(doc["summary"])
    for sec in doc["sections"]:
        if sec.get("heading"):
            r.p(sec["heading"], "h1")
        for blk in sec["blocks"]:
            r.block(blk)
    if doc.get("sources"):
        r.p("Sources", "h1")
        for s in doc["sources"]:
            r.p(f"[{s['id']}] {s['title']}" + (f" ({s['origin']})" if s.get("origin") else ""), "small")

    footer_text = " · ".join(x for x in (doc["title"], b.name) if x)
    pages = {"n": 0}

    def on_page(canvas, d):
        pages["n"] = d.page
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor(b.muted))
        canvas.drawString(0.8 * inch, 0.5 * inch, footer_text[:110])
        canvas.drawRightString(letter[0] - 0.8 * inch, 0.5 * inch, str(d.page))
        canvas.setStrokeColor(colors.HexColor(b.accent))
        canvas.setLineWidth(2)
        canvas.line(0.8 * inch, letter[1] - 0.55 * inch, 1.6 * inch, letter[1] - 0.55 * inch)
        canvas.restoreState()

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=letter, leftMargin=0.8 * inch, rightMargin=0.8 * inch, topMargin=0.8 * inch,
                      bottomMargin=0.8 * inch, title=doc["title"], author=b.name).build(
        r.flow, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue(), {"pages": pages["n"]}
