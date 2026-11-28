"""Turn an uploaded file into (a) text sections for search and (b) tables for SQL.

    PDF            pypdf          one section per page
    PowerPoint     python-pptx    one section per slide: title, text, tables, chart data, speaker notes
    Word           python-docx    one section per heading; tables as markdown
    Markdown/text  -              one section per heading (markdown) or the whole file
    Excel / CSV    pandas         one TABLE per sheet (header row detected, types inferred), plus a
                                  text section per sheet describing it, so search can find it

Sections are chunked afterwards (chunk_sections) to a size that embeds and cites well.
Legacy binary Office formats (.ppt, .doc) are not supported: save them as .pptx / .docx.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import PurePath

import pandas as pd

KINDS = {
    "pdf": "pdf",
    "pptx": "slides",
    "docx": "document",
    "xlsx": "spreadsheet", "xlsm": "spreadsheet", "xls": "spreadsheet", "csv": "spreadsheet", "tsv": "spreadsheet",
    "md": "text", "markdown": "text", "txt": "text",
}
CONTENT_TYPES = {
    "pdf": "application/pdf",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    "xls": "application/vnd.ms-excel",
    "csv": "text/csv", "tsv": "text/tab-separated-values",
    "md": "text/markdown", "markdown": "text/markdown", "txt": "text/plain",
}
LEGACY = {"ppt": "pptx", "doc": "docx"}
# Magic bytes, so a renamed file can't masquerade as another type
_ZIP, _OLE, _PDF = b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"%PDF"
MAX_TABLE_ROWS = 1_000_000
CHUNK_CHARS, CHUNK_OVERLAP = 1800, 200


class UnsupportedFile(ValueError):
    """Raised with a message meant for the user."""


@dataclass
class Section:
    location: str                 # "page 3", "slide 4", "sheet Sales", "section 2"
    text: str
    page_number: int | None = None
    heading: str | None = None


@dataclass
class SheetTable:
    sheet: str
    frame: pd.DataFrame


@dataclass
class Extracted:
    doc_kind: str
    sections: list[Section] = field(default_factory=list)
    tables: list[SheetTable] = field(default_factory=list)
    page_count: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class Chunk:
    chunk_no: int
    location: str
    page_number: int | None
    heading: str | None
    content: str


def file_ext(filename: str) -> str:
    return PurePath(filename).suffix.lower().lstrip(".")


def check_file(filename: str, head: bytes) -> tuple[str, str, str]:
    """Validate type by extension AND content. Returns (ext, doc_kind, content_type)."""
    ext = file_ext(filename)
    if ext in LEGACY:
        raise UnsupportedFile(f".{ext} files aren't supported. Save it as .{LEGACY[ext]} and upload again.")
    if ext not in KINDS:
        raise UnsupportedFile(f"Unsupported file type '.{ext or '?'}'. Upload PDF, PowerPoint (.pptx), Word (.docx), "
                              "Excel (.xlsx/.xls), CSV, Markdown or text files.")
    ok = (head.startswith(_PDF) if ext == "pdf" else head.startswith(_ZIP) if ext in ("pptx", "docx", "xlsx", "xlsm")
          else head.startswith(_OLE) if ext == "xls" else b"\x00" not in head[:4096])
    if not ok:
        raise UnsupportedFile(f"The file doesn't look like a valid .{ext} file.")
    return ext, KINDS[ext], CONTENT_TYPES[ext]


def extract(data: bytes, filename: str) -> Extracted:
    ext = file_ext(filename)
    kind = KINDS[ext]
    if ext == "pdf":
        return _pdf(data)
    if ext == "pptx":
        return _pptx(data)
    if ext == "docx":
        return _docx(data)
    if kind == "spreadsheet":
        return _spreadsheet(data, ext)
    return _text(data, markdown=ext in ("md", "markdown"))


# -- text documents -----------------------------------------------------------------------------
def _clean(t: str) -> str:
    t = t.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"[ \t ]+", " ", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def _pdf(data: bytes) -> Extracted:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise UnsupportedFile("This PDF is password-protected. Remove the password and upload again.")
    except UnsupportedFile:
        raise
    except Exception as e:  # noqa: BLE001
        raise UnsupportedFile(f"Couldn't read this PDF ({type(e).__name__}).") from e
    out = Extracted("pdf", page_count=len(reader.pages))
    for i, page in enumerate(reader.pages, start=1):
        try:
            text = _clean(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - one bad page shouldn't lose the document
            text = ""
            out.warnings.append(f"page {i} could not be read")
        if text:
            out.sections.append(Section(f"page {i}", text, page_number=i))
    chars = sum(len(s.text) for s in out.sections)
    if out.page_count and chars < 40 * out.page_count:
        out.warnings.append("little or no extractable text: the PDF may be scanned images (OCR is not supported)")
    return out


def _md_table(rows: list[list[str]]) -> str:
    rows = [[" ".join(str(c or "").split()).replace("|", "/") for c in r] for r in rows if any(str(c or "").strip() for c in r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    return "\n".join(lines + ["| " + " | ".join(r) + " |" for r in rows[1:]])


def _num(v) -> str:
    return "" if v is None else str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def _pptx(data: bytes) -> Extracted:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    try:
        prs = Presentation(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        raise UnsupportedFile(f"Couldn't read this PowerPoint file ({type(e).__name__}).") from e
    out = Extracted("slides", page_count=len(prs.slides))

    def shape_text(shape) -> list[str]:
        parts: list[str] = []
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            for s in shape.shapes:
                parts += shape_text(s)
            return parts
        if getattr(shape, "has_table", False) and shape.has_table:
            parts.append(_md_table([[c.text for c in r.cells] for r in shape.table.rows]))
        elif getattr(shape, "has_chart", False) and shape.has_chart:
            try:
                ch = shape.chart
                title = ch.chart_title.text_frame.text if ch.has_title else "Chart"
                plot = ch.plots[0]
                cats = [str(c) for c in plot.categories]
                rows = [["series", *cats]] + [[s.name, *[_num(v) for v in s.values]] for s in plot.series]
                parts.append(f"{title} (chart data)\n{_md_table(rows)}")
            except Exception:  # noqa: BLE001
                pass
        elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            t = "\n".join(p.text for p in shape.text_frame.paragraphs if p.text.strip())
            if t.strip():
                parts.append(t)
        return parts

    for i, slide in enumerate(prs.slides, start=1):
        title = slide.shapes.title.text.strip() if slide.shapes.title is not None and slide.shapes.title.has_text_frame else ""
        parts = []
        for shape in slide.shapes:
            if slide.shapes.title is not None and shape.shape_id == slide.shapes.title.shape_id:
                continue
            parts += shape_text(shape)
        if slide.has_notes_slide and (notes := slide.notes_slide.notes_text_frame.text.strip()):
            parts.append(f"Speaker notes: {notes}")
        body = _clean("\n\n".join(p for p in parts if p))
        if title or body:
            out.sections.append(Section(f"slide {i}", _clean(f"{title}\n\n{body}") if title else body,
                                        page_number=i, heading=title or None))
    return out


def _docx(data: bytes) -> Extracted:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        doc = Document(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        raise UnsupportedFile(f"Couldn't read this Word file ({type(e).__name__}).") from e
    out = Extracted("document")
    heading, buf, n = None, [], 0

    def flush():
        nonlocal buf, n
        text = _clean("\n\n".join(buf))
        if text:
            n += 1
            out.sections.append(Section(f"section {n}" + (f" ({heading[:50]})" if heading else ""), text, heading=heading))
        buf = []

    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            style = (block.style.name if block.style is not None else "") or ""
            if (style.startswith("Heading") or style == "Title") and block.text.strip():
                flush()
                heading = block.text.strip()
                buf.append(heading)
            elif block.text.strip():
                buf.append(block.text)
        elif isinstance(block, Table):
            buf.append(_md_table([[c.text for c in r.cells] for r in block.rows]))
    flush()
    out.page_count = len(out.sections)
    return out


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _text(data: bytes, markdown: bool) -> Extracted:
    text = _decode(data)
    out = Extracted("text")
    if not markdown:
        if t := _clean(text):
            out.sections.append(Section("text", t))
    else:
        heading, buf, n = None, [], 0
        for line in text.splitlines():
            m = re.match(r"^#{1,3}\s+(.+?)\s*#*$", line)
            if m and buf and _clean("\n".join(buf)):
                n += 1
                out.sections.append(Section(f"section {n}" + (f" ({heading[:50]})" if heading else ""),
                                            _clean("\n".join(buf)), heading=heading))
                buf = []
            if m:
                heading = m.group(1)
            buf.append(line)
        if t := _clean("\n".join(buf)):
            out.sections.append(Section(f"section {n + 1}" + (f" ({heading[:50]})" if heading else ""), t, heading=heading))
    out.page_count = len(out.sections)
    return out


# -- spreadsheets -----------------------------------------------------------------------------------
def slug(s: str, n: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(s).strip().lower()).strip("_")[:n].strip("_")
    return s if s and not s[0].isdigit() else f"c_{s}" if s else ""


def _header_row(raw: pd.DataFrame) -> int:
    """Position of the header row: the first of the top rows that is (nearly) as wide as the table
    and mostly text. Skips title rows such as "Q3 Vendor Scorecard" above the real header."""
    widths = raw.head(30).notna().sum(axis=1)
    target = max(1, int(widths.max() * 0.6))
    for pos in range(min(15, len(raw))):
        vals = raw.iloc[pos].dropna()
        if len(vals) >= target and sum(isinstance(v, str) for v in vals) >= 0.6 * len(vals):
            return pos
    return 0


_DATE_LIKE = re.compile(r"^\s*\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?\s*$")


def _infer(col: pd.Series) -> pd.Series:
    s = col.dropna()
    if s.empty or col.dtype != object:
        return col
    if all(isinstance(v, (pd.Timestamp,)) or hasattr(v, "isoformat") and not isinstance(v, str) for v in s):
        return pd.to_datetime(col, errors="coerce")
    as_text = s.astype(str).str.strip()
    cleaned = as_text.str.replace(r"^\((.*)\)$", r"-\1", regex=True).str.replace(r"[,$\s]", "", regex=True)
    num = pd.to_numeric(cleaned, errors="coerce")
    if num.notna().mean() >= 0.95:
        full = col.map(lambda v: v if pd.isna(v) else str(v).strip())
        full = full.str.replace(r"^\((.*)\)$", r"-\1", regex=True).str.replace(r"[,$\s]", "", regex=True)
        return pd.to_numeric(full, errors="coerce")
    if as_text.str.match(_DATE_LIKE).mean() >= 0.95:
        return pd.to_datetime(col, errors="coerce", format="mixed")
    return col.map(lambda v: None if pd.isna(v) else str(v))


def _frame(raw: pd.DataFrame) -> pd.DataFrame | None:
    raw = raw.dropna(how="all").dropna(axis=1, how="all")
    if raw.empty:
        return None
    raw = raw.reset_index(drop=True)
    pos = _header_row(raw)
    header, body = raw.iloc[pos], raw.iloc[pos + 1:]
    names, seen = [], {}
    for i, v in enumerate(header):
        base = slug(v.date().isoformat() if hasattr(v, "date") and not isinstance(v, str) else v) if pd.notna(v) else ""
        base = base or f"column_{i + 1}"
        seen[base] = seen.get(base, 0) + 1
        names.append(base if seen[base] == 1 else f"{base}_{seen[base]}")
    df = body.copy()
    df.columns = names
    df = df.dropna(how="all").reset_index(drop=True)
    if df.empty:
        return None
    for c in df.columns:
        df[c] = _infer(df[c])
    return df


def _spreadsheet(data: bytes, ext: str) -> Extracted:
    try:
        if ext in ("csv", "tsv"):
            text = _decode(data)
            sheets = {"data": pd.read_csv(io.StringIO(text), header=None, dtype=object, keep_default_na=True,
                                          sep="\t" if ext == "tsv" else None, engine="python",
                                          on_bad_lines="skip", skip_blank_lines=True)}
        else:
            sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, header=None, dtype=object,
                                   engine="xlrd" if ext == "xls" else "openpyxl")
    except Exception as e:  # noqa: BLE001
        raise UnsupportedFile(f"Couldn't read this spreadsheet ({type(e).__name__}: {str(e)[:120]}).") from e
    out = Extracted("spreadsheet", page_count=len(sheets))
    for name, raw in sheets.items():
        df = _frame(raw)
        if df is None:
            continue
        if len(df) > MAX_TABLE_ROWS:
            out.warnings.append(f"sheet {name}: kept the first {MAX_TABLE_ROWS:,} of {len(df):,} rows")
            df = df.head(MAX_TABLE_ROWS)
        out.tables.append(SheetTable(str(name), df))
    if not out.tables:
        out.warnings.append("no data found in the spreadsheet")
    return out


def sheet_section(table_name: str, sheet: str, df: pd.DataFrame, columns: list[dict]) -> Section:
    """A searchable description of one sheet: schema plus the first rows (all rows for small sheets)."""
    cols = ", ".join(f"{c['name']} ({c['type']})" for c in columns)
    shown = df if len(df) <= 60 else df.head(8)
    sample = _md_table([list(df.columns)] + [["" if pd.isna(v) else str(v) for v in r] for r in shown.itertuples(index=False)])
    note = "All rows:" if len(df) <= 60 else f"First {len(shown)} of {len(df):,} rows:"
    return Section(f"sheet {sheet}", f"Sheet '{sheet}' -> SQL table `{table_name}` ({len(df):,} rows).\n"
                                     f"Columns: {cols}\nProfile: {_profile(df)}\n\n{note}\n{sample}",
                   heading=f"Sheet {sheet}")


def _profile(df: pd.DataFrame) -> str:
    """Ranges and distinct values per column, so summaries and search see the whole sheet, not the top rows."""
    out = []
    for c in df.columns[:40]:
        s = df[c].dropna()
        if s.empty:
            continue
        if pd.api.types.is_numeric_dtype(s) or pd.api.types.is_datetime64_any_dtype(s):
            lo, hi = s.min(), s.max()
            fmt = (lambda v: v.date().isoformat()) if pd.api.types.is_datetime64_any_dtype(s) else (lambda v: f"{v:,.6g}")
            out.append(f"{c} {fmt(lo)}..{fmt(hi)}")
        else:
            vals = s.astype(str).value_counts()
            top = ", ".join(v[:30] for v in vals.index[:6])
            out.append(f"{c} {len(vals)} distinct ({top}{', ...' if len(vals) > 6 else ''})")
    return "; ".join(out)


# -- chunking -------------------------------------------------------------------------------------
def chunk_sections(sections: list[Section], max_chars: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[Chunk]:
    """Split long sections on paragraph (then line) boundaries; short sections stay whole, so a
    citation usually points at exactly one page / slide / section."""
    chunks: list[Chunk] = []
    carry = ""                                   # a heading-only section (e.g. a document title) joins the next
    for s in sections:
        if s.page_number is None and len(s.text) < 80 and "\n" not in s.text.strip():
            carry = f"{carry}\n\n{s.text}".strip()
            continue
        if carry:
            s = Section(s.location, f"{carry}\n\n{s.text}", s.page_number, s.heading)
            carry = ""
        pieces: list[str] = []
        buf = ""
        units = [u for p in s.text.split("\n\n") for u in ([p] if len(p) <= max_chars else p.split("\n"))]
        for u in units:
            while len(u) > max_chars:                      # one giant line: hard split
                pieces.append((buf + "\n\n" + u[:max_chars]).strip() if buf else u[:max_chars])
                buf, u = "", u[max_chars - overlap:]
            if buf and len(buf) + len(u) + 2 > max_chars:
                pieces.append(buf)
                buf = buf[-overlap:].split(" ", 1)[-1] + "\n\n" + u
            else:
                buf = f"{buf}\n\n{u}" if buf else u
        if buf.strip():
            pieces.append(buf)
        for i, p in enumerate(pieces):
            loc = s.location if len(pieces) == 1 else f"{s.location} (part {i + 1})"
            chunks.append(Chunk(len(chunks) + 1, loc[:80], s.page_number, s.heading, p.strip()))
    if carry:
        chunks.append(Chunk(len(chunks) + 1, "text", None, None, carry))
    return chunks
