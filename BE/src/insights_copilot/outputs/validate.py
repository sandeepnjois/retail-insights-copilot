"""Check a document model against the material, then resolve it into what the renderers draw.

Checks (errors go back to the model, which fixes them and resubmits, like a rejected chart spec):
  * references   every source_id / chart_id / image_id exists; table and chart columns exist in the source
  * shape        block fields fit the block type; decks and infographics stay within their limits
  * numbers      a number written in prose or a KPI tile must be one the user has seen: a data cell or a number
                 in the conversation (rounding and % <-> fraction allowed). Small counts, years and ids are
                 exempt. Invented or computed figures are the main way a generated report goes wrong.

Resolving replaces references with content: rows for tables, Vega-Lite with inline data for charts (plus the
native chart description PPTX / XLSX use), image bytes for images.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from insights_copilot.outputs.charts import declarative_spec, humanize, inline_data
from insights_copilot.outputs.material import Material
from insights_copilot.outputs.model import (
    Block,
    DeckSpec,
    DocumentSpec,
    InfographicSpec,
    Kpi,
)
from insights_copilot.usecase import usecase

_TOKEN = re.compile(r"(?<![\w.\[])([-−+]?)(\$?)(\d[\d,]*(?:\.\d+)?)\s?(%|pts?|bps|[kKmMbB](?![a-zA-Z]))?")
def _id_context() -> re.Pattern:
    """Words after which a number is an identifier, not a figure (week 31, section 4.2, ...); plus the pack's period
    and knowledge words."""
    uc = usecase()
    words = ["week", "wk", "q", "fy", "section", "step", "tier", "level", "page", "slide", "version", "v",
             uc.period.name, uc.period.name.split()[-1], str((uc.raw.get("context") or {}).get("knowledge_short", ""))]
    return re.compile(r"(?i)(" + "|".join(sorted({re.escape(w) for w in words if w}, key=len, reverse=True)) + r")\s*$")


_ID_CONTEXT = _id_context()


@dataclass
class Check:
    errors: list[str] = field(default_factory=list)
    ungrounded: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)   # source ids used (for the Sources list and the audit)

    def use(self, sid: str) -> None:
        if sid and sid not in self.sources:
            self.sources.append(sid)


class Grounding:
    """Is a written number one the user has seen?"""

    def __init__(self, numbers: list[float]):
        self.exact: set[float] = set()
        self.values = [abs(n) for n in numbers]
        for n in self.values:
            for d in (0, 1, 2):
                self.exact.add(round(n, d))
                self.exact.add(round(n * 100, d))     # 0.984 shown as 98.4%
                self.exact.add(round(n / 100, d + 2) if n >= 1 else round(n, d))

    def ok(self, text: str) -> list[str]:
        bad = []
        for m in _TOKEN.finditer(text or ""):
            _, cur, digits, unit = m.groups()
            raw = digits.replace(",", "")
            try:
                v = abs(float(raw))
            except ValueError:
                continue
            before = text[max(0, m.start() - 14):m.start()]
            decimals = len(raw.split(".")[1]) if "." in raw else 0
            if (not cur and not unit and decimals == 0 and (v <= 12 or 1990 <= v <= 2100)) or _ID_CONTEXT.search(before):
                continue
            mult = {"k": 1e3, "m": 1e6, "b": 1e9}.get((unit or "").lower(), 1) if unit not in ("%",) else 1
            if mult > 1:
                target = v * mult
                if any(abs(n - target) <= max(0.051 * target, 1) for n in self.values):
                    continue
            elif round(v, decimals) in self.exact:
                continue
            bad.append(m.group(0).strip())
        return bad


def _text_of(b: Block) -> list[str]:
    return [b.text, *b.items, b.caption, b.title]


class Resolver:
    def __init__(self, material: Material, load_image: Callable[[str], bytes] | None = None):
        self.m = material
        self.g = Grounding(material.numbers())
        self.load_image = load_image

    # -- checks ---------------------------------------------------------------------------------
    def _ground(self, chk: Check, where: str, *texts: str) -> None:
        for t in texts:
            for tok in self.g.ok(t or ""):
                chk.ungrounded.append(f"{where}: '{tok}'")

    def _cites(self, chk: Check, *texts: str) -> None:
        for t in texts:
            for sid in re.findall(r"\[([DSUM]\d+)\]", t or ""):
                if sid in self.m.sources:
                    chk.use(sid)
                else:
                    chk.errors.append(f"citation [{sid}] is not a source of this conversation")

    def _source(self, chk: Check, where: str, sid: str, need_rows: bool = True):
        s = self.m.sources.get(sid)
        if not s:
            chk.errors.append(f"{where}: unknown source '{sid}'. Sources: {', '.join(self.m.sources) or 'none'}.")
            return None
        if need_rows and not s.rows:
            chk.errors.append(f"{where}: source {sid} has no rows (it is a text passage); quote it in prose instead.")
            return None
        chk.use(sid)
        return s

    def _kpi(self, chk: Check, where: str, k: Kpi) -> None:
        self._source(chk, where, k.source_id, need_rows=False)
        if not re.search(r"\d", k.value) or len(k.value) > 16:
            chk.errors.append(f"{where}: a KPI tile shows one number as its value (e.g. '97.5%', '$1.2M'); put names "
                              f"and words in the label. Got value '{k.value}'.")
        self._ground(chk, where, k.value, k.delta, k.note)

    def check_block(self, chk: Check, b: Block, where: str) -> None:
        if b.type in ("heading", "paragraph", "callout") and not b.text.strip():
            chk.errors.append(f"{where}: {b.type} needs text.")
        if b.type == "bullets" and not b.items:
            chk.errors.append(f"{where}: bullets need items.")
        if b.type == "table":
            s = self._source(chk, where, b.source_id)
            if s:
                missing = [c for c in [*b.columns, *b.labels] if c not in s.columns]
                if missing:
                    chk.errors.append(f"{where}: columns {missing} not in {s.id}. Columns: {', '.join(s.columns)}.")
        if b.type == "chart":
            if b.chart_id:
                c = self.m.charts.get(b.chart_id)
                if not c:
                    chk.errors.append(f"{where}: unknown chart '{b.chart_id}'. Charts: {', '.join(self.m.charts) or 'none'}.")
                else:
                    for sid in c.source_ids:
                        chk.use(sid)
            else:
                s = self._source(chk, where, b.source_id)
                if not b.chart or not b.x or not b.y:
                    chk.errors.append(f"{where}: a new chart needs chart (kind), source_id, x and y (or a chart_id).")
                elif s:
                    missing = [c for c in [b.x, *b.y, *([b.series] if b.series else [])] if c not in s.columns]
                    if missing:
                        chk.errors.append(f"{where}: chart columns {missing} not in {s.id}. Columns: {', '.join(s.columns)}.")
                    if b.chart in ("pie", "donut") and (len(b.y) != 1 or len(s.rows) > 8):
                        chk.errors.append(f"{where}: pie / donut takes one measure and at most 8 slices; use a bar chart.")
        if b.type == "kpis":
            if not 1 <= len(b.kpis) <= 4:
                chk.errors.append(f"{where}: kpis takes 1-4 tiles.")
            for i, k in enumerate(b.kpis, 1):
                self._kpi(chk, f"{where} kpi {i}", k)
        if b.type == "image" and b.image_id not in self.m.images:
            chk.errors.append(f"{where}: unknown image '{b.image_id}'. Generate it first with generate_image.")
        if b.type in ("heading", "paragraph", "bullets", "callout"):
            self._ground(chk, where, *_text_of(b))
        self._cites(chk, *_text_of(b))

    def check_document(self, d: DocumentSpec) -> Check:
        chk = Check()
        if not d.sections and not d.summary:
            chk.errors.append("The document has no content: add a summary and sections.")
        self._ground(chk, "summary", d.summary)
        self._cites(chk, d.summary, d.title, d.subtitle)
        for i, sec in enumerate(d.sections, 1):
            self._ground(chk, f"section {i} heading", sec.heading)
            for j, b in enumerate(sec.blocks, 1):
                self.check_block(chk, b, f"section {i} block {j} ({b.type})")
        return chk

    def check_deck(self, d: DeckSpec, max_slides: int) -> Check:
        chk = Check()
        if not d.slides:
            chk.errors.append("The deck has no slides.")
        if len(d.slides) > max_slides:
            chk.errors.append(f"At most {max_slides} slides.")
        empty = [i for i, s in enumerate(d.slides, 1) if s.layout in ("content", "two_column") and not s.blocks]
        if empty:
            chk.errors.append(f"slides {empty}: a content slide needs 1-3 blocks under its title (kpis, chart, table, "
                              "bullets...). A title alone is an empty slide; use layout 'section' for a divider.")
        data_blocks = [b for s in d.slides for b in s.blocks if b.type in ("kpis", "chart", "table")]
        if any(src.rows for src in self.m.sources.values()) and d.slides and not data_blocks:
            chk.errors.append("The deck shows none of the conversation's data: add chart, table or kpis blocks that "
                              "reference the sources (D#) or charts (C#).")
        for i, s in enumerate(d.slides, 1):
            if len(s.blocks) > 3:
                chk.errors.append(f"slide {i}: at most 3 blocks per slide; split it.")
            if s.layout == "two_column" and len(s.blocks) < 2:
                chk.errors.append(f"slide {i}: two_column needs 2 blocks.")
            self._ground(chk, f"slide {i} title", s.title, s.subtitle)
            self._cites(chk, s.title, s.subtitle, s.notes)
            for j, b in enumerate(s.blocks, 1):
                self.check_block(chk, b, f"slide {i} block {j} ({b.type})")
        return chk

    def check_infographic(self, g: InfographicSpec) -> Check:
        chk = Check()
        if not g.kpis and not g.chart:
            chk.errors.append("An infographic needs headline kpis and/or a chart.")
        if len(g.kpis) > 4:
            chk.errors.append("At most 4 kpis.")
        if len(g.takeaways) > 4:
            chk.errors.append("At most 4 takeaways.")
        for i, k in enumerate(g.kpis, 1):
            self._kpi(chk, f"kpi {i}", k)
        if g.chart:
            self.check_block(chk, g.chart.model_copy(update={"type": "chart"}), "chart")
        for i, t in enumerate(g.takeaways, 1):
            self._ground(chk, f"takeaway {i}", t)
        self._ground(chk, "subtitle", g.subtitle, g.footnote)
        self._cites(chk, g.subtitle, g.footnote, *g.takeaways)
        if g.image_id and g.image_id not in self.m.images:
            chk.errors.append(f"unknown image '{g.image_id}'.")
        return chk

    # -- resolve --------------------------------------------------------------------------------
    def rows(self, sid: str) -> list[dict]:
        return self.m.sources[sid].rows

    def resolve_block(self, b: Block) -> dict[str, Any]:
        out: dict[str, Any] = b.model_dump()
        if b.type == "table":
            s = self.m.sources[b.source_id]
            cols = b.columns or s.columns
            out["columns"] = [(c, b.labels.get(c) or humanize(c)) for c in cols]
            out["rows"] = s.rows[: max(1, min(b.max_rows, 200))]
            out["total_rows"] = len(s.rows)
            out["source_title"] = s.title
        elif b.type == "chart":
            if b.chart_id:
                c = self.m.charts[b.chart_id]
                out["vega"] = inline_data(c.spec, {sid: self.rows(sid) for sid in c.source_ids if sid in self.m.sources})
                out["title"] = b.title or c.title
                out["native"] = None
                out["source_ids"] = c.source_ids
            else:
                rows = self.rows(b.source_id)
                out["vega"] = declarative_spec(b.chart or "column", b.x, b.y, b.series, rows, b.labels)
                out["title"] = b.title or self.m.sources[b.source_id].title
                out["native"] = {"kind": b.chart, "x": b.x, "y": b.y, "series": b.series, "rows": rows,
                                 "labels": {c: b.labels.get(c) or humanize(c) for c in [b.x, *b.y, b.series] if c}}
                out["source_ids"] = [b.source_id]
        elif b.type == "image":
            img = self.m.images[b.image_id]
            out["png"] = self.load_image(img.storage_key) if self.load_image else b""
            out["title"] = b.title or ""
        return out

    def source_list(self, ids: list[str]) -> list[dict]:
        return [{"id": sid, "title": self.m.sources[sid].title, "origin": self.m.sources[sid].origin,
                 "kind": self.m.sources[sid].kind} for sid in ids if sid in self.m.sources]


def problems(chk: Check, attempt: int, max_strict: int = 2) -> str | None:
    """The message for the model, or None when the spec can be rendered. Unsupported numbers block rendering
    for the first `max_strict` attempts; after that the file is made and the numbers are recorded as warnings."""
    msgs = list(chk.errors)
    if chk.ungrounded and attempt < max_strict:
        msgs.append("These numbers don't appear in the conversation's data or answers. Use the exact figures "
                    "from the sources (copy them), or rephrase without a number: " + "; ".join(chk.ungrounded[:12]))
    if not msgs:
        return None
    return "Not created. Fix these and call the tool again:\n- " + "\n- ".join(msgs[:15])
