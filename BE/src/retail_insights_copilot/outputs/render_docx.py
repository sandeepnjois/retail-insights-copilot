"""DOCX renderer (python-docx): cover, summary, sections of blocks, sources appendix, branded footer."""

from __future__ import annotations

import io

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from retail_insights_copilot.outputs import charts
from retail_insights_copilot.outputs.brand import Brand, rgb
from retail_insights_copilot.outputs.text import fmt, is_number, runs, today_label

LIGHT = {"info": "EAF2FC", "good": "E6F4EE", "warn": "FDF3E1", "bad": "FBEAEA"}


def _color(hex_color: str) -> RGBColor:
    return RGBColor(*rgb(hex_color))


def _shade(cell, hex_fill: str) -> None:
    tc = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill.lstrip("#"))
    tc.append(shd)


def _widths(table, total, n: int) -> None:
    """Full-width table with equal columns (Word otherwise shrinks columns to their content)."""
    table.autofit = False
    for row in table.rows:
        for cell in row.cells:
            cell.width = int(total / n)


def _tight(p) -> None:
    p.paragraph_format.space_after = Pt(1)
    p.paragraph_format.space_before = Pt(1)


def _add_runs(p, text: str, size: float | None = None, color: str | None = None, bold: bool = False) -> None:
    for t, b, i in runs(text):
        r = p.add_run(t)
        r.bold = b or bold
        r.italic = i
        if size:
            r.font.size = Pt(size)
        if color:
            r.font.color.rgb = _color(color)


def _page_number(p) -> None:
    run = p.add_run()
    for tag, text in (("begin", None), (None, "PAGE"), ("end", None)):
        if tag:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), tag)
        else:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = text
        run._r.append(el)


class DocxRenderer:
    def __init__(self, b: Brand):
        self.b = b
        self.doc = Document(str(b.docx_template)) if b.docx_template else Document()
        st = self.doc.styles["Normal"]
        st.font.name = b.font
        st.font.size = Pt(10.5)
        for name, size in (("Heading 1", 16), ("Heading 2", 13), ("Heading 3", 11.5), ("Title", 26)):
            if name in self.doc.styles:
                s = self.doc.styles[name]
                s.font.name, s.font.size, s.font.color.rgb = b.font, Pt(size), _color(b.primary)
        sec = self.doc.sections[0]
        sec.left_margin = sec.right_margin = Inches(0.9)
        sec.top_margin = sec.bottom_margin = Inches(0.8)
        self.width = sec.page_width - sec.left_margin - sec.right_margin

    def cover(self, title: str, subtitle: str) -> None:
        if self.b.logo:
            self.doc.add_picture(str(self.b.logo), height=Inches(0.5))
        self.doc.add_paragraph(title, style="Title")
        if subtitle:
            p = self.doc.add_paragraph()
            _add_runs(p, subtitle, size=13, color=self.b.muted)
        p = self.doc.add_paragraph()
        _add_runs(p, " · ".join(x for x in (self.b.name, today_label()) if x), size=9.5, color=self.b.muted)

    def footer(self, text: str) -> None:
        p = self.doc.sections[0].footer.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        _add_runs(p, f"{text}  ·  ", size=8, color=self.b.muted)
        _page_number(p)

    def heading(self, text: str, level: int) -> None:
        self.doc.add_heading(text, level=max(1, min(3, level)))

    def paragraph(self, text: str) -> None:
        p = self.doc.add_paragraph()
        _add_runs(p, text)
        p.paragraph_format.space_after = Pt(6)

    def bullets(self, items: list[str], numbered: bool) -> None:
        for it in items:
            p = self.doc.add_paragraph(style="List Number" if numbered else "List Bullet")
            _add_runs(p, it)

    def callout(self, text: str, tone: str) -> None:
        t = self.doc.add_table(rows=1, cols=1)
        cell = t.cell(0, 0)
        _shade(cell, LIGHT.get(tone, LIGHT["info"]))
        p = cell.paragraphs[0]
        _add_runs(p, text)
        _widths(t, self.width, 1)
        self.doc.add_paragraph()

    def caption(self, text: str) -> None:
        if text:
            p = self.doc.add_paragraph()
            _add_runs(p, text, size=9, color=self.b.muted)
            for r in p.runs:
                r.italic = True

    def title_line(self, text: str) -> None:
        if text:
            p = self.doc.add_paragraph()
            _add_runs(p, text, size=11, bold=True, color=self.b.ink)
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.keep_with_next = True

    def table(self, blk: dict) -> None:
        self.title_line(blk.get("title") or "")
        cols, rows = blk["columns"], blk["rows"]
        t = self.doc.add_table(rows=1, cols=len(cols))
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, (_, label) in enumerate(cols):
            c = t.rows[0].cells[i]
            _shade(c, self.b.primary)
            c.paragraphs[0].text = ""
            _add_runs(c.paragraphs[0], label, size=9, color="#ffffff", bold=True)
        for r in rows:
            cells = t.add_row().cells
            for i, (k, _) in enumerate(cols):
                p = cells[i].paragraphs[0]
                _tight(p)
                _add_runs(p, fmt(r.get(k)), size=9)
                if is_number(r.get(k)):
                    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        _widths(t, self.width, len(cols))
        note = f"Showing {len(rows)} of {blk['total_rows']} rows." if blk["total_rows"] > len(rows) else ""
        self.caption(" ".join(x for x in (blk.get("caption"), note) if x))
        self.doc.add_paragraph()

    def chart(self, blk: dict) -> None:
        self.title_line(blk.get("title") or "")
        png = charts.png(blk["vega"], self.b, width=700, height=320)
        self.doc.add_picture(io.BytesIO(png), width=self.width)
        self.caption(blk.get("caption") or "")

    def kpis(self, items: list[dict]) -> None:
        t = self.doc.add_table(rows=1, cols=len(items))
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, k in enumerate(items):
            c = t.rows[0].cells[i]
            _shade(c, self.b.surface)
            p = c.paragraphs[0]
            _add_runs(p, k["value"], size=20, bold=True, color=self.b.tone(k.get("status", "neutral")))
            p2 = c.add_paragraph()
            _add_runs(p2, k["label"], size=9, color=self.b.ink)
            if k.get("delta"):
                p3 = c.add_paragraph()
                _add_runs(p3, k["delta"], size=9, color=self.b.tone(k.get("status", "neutral")))
            if k.get("note"):
                p4 = c.add_paragraph()
                _add_runs(p4, k["note"], size=8, color=self.b.muted)
            for par in c.paragraphs:
                _tight(par)
        _widths(t, self.width, len(items))
        self.doc.add_paragraph()

    def image(self, blk: dict) -> None:
        self.title_line(blk.get("title") or "")
        if blk.get("png"):
            self.doc.add_picture(io.BytesIO(blk["png"]), width=min(self.width, Inches(5.5)))
        self.caption(blk.get("caption") or "")

    def block(self, blk: dict) -> None:
        t = blk["type"]
        if t == "heading":
            self.heading(blk["text"], blk.get("level", 2))
        elif t == "paragraph":
            self.paragraph(blk["text"])
        elif t == "bullets":
            self.bullets(blk["items"], blk.get("numbered", False))
        elif t == "callout":
            self.callout(blk["text"], blk.get("tone", "info"))
        elif t == "table":
            self.table(blk)
        elif t == "chart":
            self.chart(blk)
        elif t == "kpis":
            self.kpis(blk["kpis"])
        elif t == "image":
            self.image(blk)

    def sources(self, items: list[dict]) -> None:
        if not items:
            return
        self.heading("Sources", 1)
        for s in items:
            p = self.doc.add_paragraph(style="List Bullet")
            _add_runs(p, f"[{s['id']}] {s['title']}" + (f" ({s['origin']})" if s.get("origin") else ""), size=9)

    def bytes(self) -> bytes:
        buf = io.BytesIO()
        self.doc.save(buf)
        return buf.getvalue()


def render(doc: dict, b: Brand) -> tuple[bytes, dict]:
    """doc: resolved document {title, subtitle, summary, sections: [{heading, blocks}], sources}."""
    r = DocxRenderer(b)
    r.cover(doc["title"], doc.get("subtitle", ""))
    r.footer(" · ".join(x for x in (doc["title"], b.name) if x))
    if doc.get("summary"):
        r.heading("Summary", 1)
        r.paragraph(doc["summary"])
    for sec in doc["sections"]:
        if sec.get("heading"):
            r.heading(sec["heading"], 1)
        for blk in sec["blocks"]:
            r.block(blk)
    r.sources(doc.get("sources") or [])
    return r.bytes(), {"sections": len(doc["sections"])}
