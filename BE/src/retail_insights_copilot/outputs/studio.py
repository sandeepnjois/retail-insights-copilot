"""Output studio: document model in, files out. Validates against the material, resolves references, renders.
No I/O of its own (the MCP server stores the files), so it runs the same in tests and in the server."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from retail_insights_copilot.outputs import render_data, render_docx, render_infographic, render_pdf, render_pptx
from retail_insights_copilot.outputs.brand import Brand
from retail_insights_copilot.outputs.material import Material
from retail_insights_copilot.outputs.model import FORMAT_INFO, DeckSpec, DocumentSpec, InfographicSpec
from retail_insights_copilot.outputs.text import safe_filename
from retail_insights_copilot.outputs.validate import Check, Resolver, problems
from retail_insights_copilot.typography import no_em_dash, scrub


class SpecRejected(ValueError):
    """The model's spec has problems it must fix; the message lists them."""


@dataclass
class Rendered:
    kind: str
    format: str
    title: str
    filename: str
    content_type: str
    data: bytes
    meta: dict = field(default_factory=dict)
    source_ids: list[str] = field(default_factory=list)
    spec: dict | None = None


class Studio:
    def __init__(self, material: Material, brand: Brand, load_image: Callable[[str], bytes] | None = None,
                 max_slides: int = 20):
        self.m, self.b = material, brand
        self.r = Resolver(material, load_image)
        self.max_slides = max_slides

    def _gate(self, chk: Check, attempt: int) -> None:
        msg = problems(chk, attempt)
        if msg:
            raise SpecRejected(msg)

    def _file(self, kind_fmt: str, title: str, data: bytes, meta: dict, chk: Check, spec: dict | None,
              kind: str | None = None) -> Rendered:
        k, ctype = FORMAT_INFO[kind_fmt]
        if chk.ungrounded:
            meta = {**meta, "unverified_numbers": chk.ungrounded[:20]}
        return Rendered(kind or k, kind_fmt, title, safe_filename(title, kind_fmt), ctype, data, meta,
                        list(chk.sources), spec)

    # -- documents ------------------------------------------------------------------------------
    def document(self, spec: DocumentSpec, formats: list[str], attempt: int = 0) -> list[Rendered]:
        spec = DocumentSpec.model_validate(scrub(spec.model_dump()))       # house style: no em dashes
        formats = [f for f in dict.fromkeys(formats or ["docx"]) if f in ("docx", "pdf", "md")] or ["docx"]
        chk = self.r.check_document(spec)
        self._gate(chk, attempt)
        resolved = {"title": spec.title, "subtitle": spec.subtitle, "summary": spec.summary,
                    "sections": [{"heading": s.heading, "blocks": [self.r.resolve_block(b) for b in s.blocks]}
                                 for s in spec.sections],
                    "sources": self.r.source_list(chk.sources) if spec.include_sources else []}
        renderers = {"docx": render_docx.render, "pdf": render_pdf.render, "md": render_data.markdown}
        out = []
        for f in formats:
            data, meta = renderers[f](scrub(resolved), self.b)   # incl. quoted sources
            out.append(self._file(f, spec.title, data, meta, chk, spec.model_dump()))
        return out

    def deck(self, spec: DeckSpec, attempt: int = 0) -> Rendered:
        spec = DeckSpec.model_validate(scrub(spec.model_dump()))
        chk = self.r.check_deck(spec, self.max_slides)
        self._gate(chk, attempt)
        slides = []
        for s in spec.slides:
            per = Check()
            for b in s.blocks:
                self.r.check_block(per, b, "")
            self.r._cites(per, s.title, s.subtitle, s.notes)
            slides.append({"layout": s.layout, "title": s.title, "subtitle": s.subtitle, "notes": s.notes,
                           "blocks": [self.r.resolve_block(b) for b in s.blocks],
                           "sources": self.r.source_list(per.sources)})
        data, meta = render_pptx.render(scrub({"title": spec.title, "subtitle": spec.subtitle, "slides": slides}), self.b)
        return self._file("pptx", spec.title, data, meta, chk, spec.model_dump())

    def infographic(self, spec: InfographicSpec, attempt: int = 0) -> Rendered:
        spec = InfographicSpec.model_validate(scrub(spec.model_dump()))
        chk = self.r.check_infographic(spec)
        self._gate(chk, attempt)
        chart = self.r.resolve_block(spec.chart.model_copy(update={"type": "chart"})) if spec.chart else None
        img = self.m.images.get(spec.image_id) if spec.image_id else None
        g = {"title": spec.title, "subtitle": spec.subtitle, "kpis": [k.model_dump() for k in spec.kpis],
             "chart": chart, "takeaways": spec.takeaways, "orientation": spec.orientation,
             "footnote": spec.footnote, "sources": self.r.source_list(chk.sources),
             "image_png": self.r.load_image(img.storage_key) if img and self.r.load_image else None}
        data, meta = render_infographic.render(scrub(g), self.b)
        return self._file("png", spec.title, data, meta, chk, spec.model_dump(), kind="infographic")

    # -- data -----------------------------------------------------------------------------------
    def data(self, source_ids: list[str], fmt: str, title: str = "") -> list[Rendered]:
        title = no_em_dash(title)
        ids = list(dict.fromkeys(source_ids))
        missing = [s for s in ids if s not in self.m.sources]
        empty = [s for s in ids if s in self.m.sources and not self.m.sources[s].rows]
        if not ids or missing or empty:
            raise SpecRejected("Not created: " + (
                f"unknown sources {missing}. Sources: {', '.join(self.m.sources) or 'none'}." if missing else
                f"{empty} have no rows (text passages can't be exported as data)." if empty else
                "give the source ids to export."))
        srcs = [self.m.sources[s] for s in ids]
        chk = Check(sources=ids)
        if fmt == "csv":
            return [self._file("csv", s.title, *render_data.csv_bytes(s), Check(sources=[s.id]), None) for s in srcs]
        name = title or (srcs[0].title if len(srcs) == 1 else self.m.title or "Data export")
        data, meta = render_data.xlsx(srcs, self.b, name)
        return [self._file("xlsx", name, data, meta, chk, None)]
