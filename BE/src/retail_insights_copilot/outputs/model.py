"""The document model: one format-neutral description of an output, written by the Report Builder's LLM and
rendered deterministically into files (renderers in this package).

    DocumentSpec ──► DOCX · PDF · Markdown          DeckSpec ──► PPTX
    InfographicSpec ──► PNG                          export_data(source ids) ──► XLSX · CSV

Content is referenced, never retyped: tables and charts point at a conversation source by id (D1..) or reuse a
chart the user already saw (C1..), images point at a generated image (I1..). The renderers attach the real rows,
so a file can't contain numbers the data doesn't hold. Prose is free text, checked for invented numbers
(outputs/validate.py).

Blocks are one flat object with a `type` and the fields that type uses: simpler for a model to fill than a
union of shapes, and validated per type in validate.py.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

BlockType = Literal["heading", "paragraph", "bullets", "table", "chart", "kpis", "image", "callout"]
ChartKind = Literal["bar", "column", "line", "area", "pie", "donut"]
Tone = Literal["info", "good", "warn", "bad"]
Status = Literal["good", "warn", "bad", "neutral"]


class Kpi(BaseModel):
    label: str = Field(description="What the number is, e.g. 'Net sales vs plan, Q3'.")
    value: str = Field(description="One number as displayed, copied from a source, e.g. '98.4%' or '$1,204,330'. Names go in the label.")
    source_id: str = Field(description="The source (D#) the value comes from.")
    delta: str = Field("", description="Optional change, as displayed, e.g. '-1.6 pts vs plan' (from a source).")
    status: Status = Field("neutral", description="good / warn / bad colours the tile; neutral by default.")
    note: str = Field("", description="Optional short context line.")


class Block(BaseModel):
    type: BlockType
    text: str = Field("", description="heading / paragraph / callout text. Markdown **bold** and *italic*; keep "
                                      "citations like [D1] after the facts they support.")
    level: int = Field(2, description="heading level 1-3.")
    items: list[str] = Field(default_factory=list, description="bullets: the items (markdown bold/italic allowed).")
    numbered: bool = Field(False, description="bullets: numbered list.")
    tone: Tone = Field("info", description="callout: info / good / warn / bad.")
    source_id: str = Field("", description="table / chart: the source (D#) whose rows are shown.")
    columns: list[str] = Field(default_factory=list, description="table: columns to show, in order (default: all).")
    labels: dict[str, str] = Field(default_factory=dict, description="table / chart: display names for columns.")
    max_rows: int = Field(25, description="table: at most this many rows (the full data goes in a spreadsheet).")
    chart_id: str = Field("", description="chart: reuse a chart from the conversation (C#) exactly as the user saw it.")
    chart: ChartKind | None = Field(None, description="chart (new): bar | column | line | area | pie | donut.")
    x: str = Field("", description="chart (new): category / period column.")
    y: list[str] = Field(default_factory=list, description="chart (new): measure column(s); one for pie / donut.")
    series: str = Field("", description="chart (new): optional column that splits lines / bars into series.")
    title: str = Field("", description="table / chart / image: title shown above it.")
    caption: str = Field("", description="table / chart / image: one-line takeaway shown under it.")
    kpis: list[Kpi] = Field(default_factory=list, description="kpis: 1-4 headline numbers shown as tiles.")
    image_id: str = Field("", description="image: a generated image (I#).")


class Section(BaseModel):
    heading: str = ""
    blocks: list[Block] = Field(default_factory=list)


class DocumentSpec(BaseModel):
    title: str
    subtitle: str = ""
    summary: str = Field("", description="Executive summary shown first (2-4 sentences, with citations).")
    sections: list[Section] = Field(default_factory=list)
    include_sources: bool = Field(True, description="Append a Sources list for the ids cited.")


SlideLayout = Literal["title", "section", "content", "two_column", "closing"]


class Slide(BaseModel):
    layout: SlideLayout = Field("content", description="title (cover) | section (divider) | content | two_column "
                                                       "(first block left, rest right) | closing.")
    title: str = ""
    subtitle: str = ""
    blocks: list[Block] = Field(default_factory=list, description="At most 3 blocks: e.g. kpis + chart, or bullets.")
    notes: str = Field("", description="Speaker notes.")


class DeckSpec(BaseModel):
    title: str
    subtitle: str = ""
    slides: list[Slide] = Field(default_factory=list)


class InfographicSpec(BaseModel):
    title: str
    subtitle: str = ""
    kpis: list[Kpi] = Field(default_factory=list, description="2-4 headline numbers.")
    chart: Block | None = Field(None, description="Optional chart block (chart_id, or a new chart over a source).")
    takeaways: list[str] = Field(default_factory=list, description="2-4 short takeaways (with citations).")
    image_id: str = Field("", description="Optional generated illustration (I#) for the header.")
    orientation: Literal["portrait", "landscape"] = "portrait"
    footnote: str = ""


FORMAT_INFO: dict[str, tuple[str, str]] = {   # format -> (kind, content type)
    "docx": ("document", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "pdf": ("document", "application/pdf"),
    "md": ("document", "text/markdown; charset=utf-8"),
    "pptx": ("deck", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    "xlsx": ("spreadsheet", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "csv": ("data", "text/csv; charset=utf-8"),
    "png": ("image", "image/png"),
}
