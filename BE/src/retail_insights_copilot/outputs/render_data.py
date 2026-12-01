"""Spreadsheet and data renderers: XLSX (xlsxwriter: one formatted sheet per source + an About sheet, optional
native chart) and CSV (one file per source, UTF-8 with BOM so Excel opens it cleanly). Markdown for documents
lives here too: plain text that pastes into wikis and tickets."""

from __future__ import annotations

import csv
import io
import re

import xlsxwriter

from retail_insights_copilot.outputs.brand import Brand
from retail_insights_copilot.outputs.charts import humanize
from retail_insights_copilot.outputs.material import Source
from retail_insights_copilot.outputs.text import fmt, is_number, plain, today_label


def _sheet_name(title: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\]", "", title)[:28].strip() or "Data"
    name, i = base, 2
    while name.lower() in used:
        name = f"{base[:25]} {i}"
        i += 1
    used.add(name.lower())
    return name


def xlsx(sources: list[Source], b: Brand, title: str, charts: bool = True) -> tuple[bytes, dict]:
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "strings_to_numbers": False})
    head = wb.add_format({"bold": True, "font_color": "#ffffff", "bg_color": b.primary, "border": 0, "valign": "vcenter",
                          "text_wrap": True, "font_name": b.font})
    cell = wb.add_format({"font_name": b.font})
    num = wb.add_format({"font_name": b.font, "num_format": "#,##0.##"})
    integer = wb.add_format({"font_name": b.font, "num_format": "#,##0"})
    h1 = wb.add_format({"bold": True, "font_size": 16, "font_color": b.primary, "font_name": b.font})
    muted = wb.add_format({"font_color": b.muted, "font_name": b.font, "text_wrap": True, "valign": "top"})
    bold = wb.add_format({"bold": True, "font_name": b.font, "valign": "top"})

    about = wb.add_worksheet("About")
    used = {"about"}
    about.write(0, 0, title, h1)
    about.write(1, 0, " · ".join(x for x in (b.name, f"Generated {today_label()}") if x), muted)
    about.write_row(3, 0, ["Sheet", "Source", "Rows", "From"], head)
    about.set_column(0, 0, 28)
    about.set_column(1, 1, 52)
    about.set_column(2, 2, 10)
    about.set_column(3, 3, 60)
    rows_total = 0
    for i, s in enumerate(sources):
        name = _sheet_name(s.title, used)
        ws = wb.add_worksheet(name)
        cols = s.columns
        ws.write_row(0, 0, [humanize(c) for c in cols], head)
        ws.set_row(0, 30)
        for r, row in enumerate(s.rows, 1):
            for c, key in enumerate(cols):
                v = row.get(key)
                if is_number(v):
                    ws.write_number(r, c, v, integer if isinstance(v, int) or float(v).is_integer() else num)
                elif v is None:
                    ws.write_blank(r, c, None, cell)
                else:
                    ws.write_string(r, c, str(v), cell)
        for c, key in enumerate(cols):
            width = max([len(humanize(key))] + [len(fmt(r.get(key))) for r in s.rows[:200]])
            ws.set_column(c, c, min(max(10, width + 2), 48))
        ws.freeze_panes(1, 0)
        if s.rows:
            ws.autofilter(0, 0, len(s.rows), max(0, len(cols) - 1))
        measure = next((c for c, k in enumerate(cols) if s.rows and is_number(s.rows[0].get(k))
                        and not re.search(r"(^|_)(id|week|year|month|day|no)$", k)), None)
        if charts and measure is not None and 2 <= len(s.rows) <= 60 and len(cols) >= 2:
            ch = wb.add_chart({"type": "column"})
            ch.add_series({"name": humanize(cols[measure]), "categories": [name, 1, 0, len(s.rows), 0],
                           "values": [name, 1, measure, len(s.rows), measure], "fill": {"color": b.series[0]},
                           "gap": 60})
            ch.set_title({"name": s.title[:80], "name_font": {"size": 12, "bold": True}})
            ch.set_legend({"none": True})
            ch.set_size({"width": 640, "height": 320})
            ws.insert_chart(1, len(cols) + 1, ch)
        about.write_url(4 + i, 0, f"internal:'{name}'!A1", string=name)
        about.write(4 + i, 1, f"[{s.id}] {s.title}", bold)
        about.write(4 + i, 2, len(s.rows), integer)
        about.write(4 + i, 3, (s.origin or "") + (" (first rows only: the result was truncated)" if s.truncated else ""),
                    muted)
        rows_total += len(s.rows)
    wb.close()
    return buf.getvalue(), {"sheets": len(sources), "rows": rows_total}


def csv_bytes(s: Source) -> tuple[bytes, dict]:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(s.columns)
    for r in s.rows:
        w.writerow(["" if r.get(k) is None else r.get(k) for k in s.columns])
    return ("﻿" + buf.getvalue()).encode("utf-8"), {"rows": len(s.rows)}


def markdown(doc: dict, b: Brand) -> tuple[bytes, dict]:
    out = [f"# {doc['title']}"]
    if doc.get("subtitle"):
        out.append(f"_{doc['subtitle']}_")
    out.append(f"{b.name + ' · ' if b.name else ''}{today_label()}\n")
    if doc.get("summary"):
        out += ["## Summary", doc["summary"], ""]
    for sec in doc["sections"]:
        if sec.get("heading"):
            out.append(f"## {sec['heading']}")
        for blk in sec["blocks"]:
            t = blk["type"]
            if t == "heading":
                out.append(f"{'#' * (max(1, min(3, blk.get('level', 2))) + 1)} {blk['text']}")
            elif t in ("paragraph", "callout"):
                out.append(("> " if t == "callout" else "") + blk["text"])
            elif t == "bullets":
                out += [f"{i + 1}. {x}" if blk.get("numbered") else f"- {x}" for i, x in enumerate(blk["items"])]
            elif t == "kpis":
                out += [f"- **{k['value']}** {k['label']}" + (f" ({k['delta']})" if k.get("delta") else "")
                        for k in blk["kpis"]]
            elif t == "table":
                if blk.get("title"):
                    out.append(f"**{blk['title']}**\n")
                cols = blk["columns"]
                out.append("| " + " | ".join(lab for _, lab in cols) + " |")
                out.append("|" + "|".join("---:" if blk["rows"] and is_number(blk["rows"][0].get(k)) else "---"
                                          for k, _ in cols) + "|")
                out += ["| " + " | ".join(fmt(r.get(k)).replace("|", "/") for k, _ in cols) + " |" for r in blk["rows"]]
            elif t == "chart":
                out.append(f"_Chart: {plain(blk.get('title') or '')}_ (see the DOCX / PDF version)")
            elif t == "image":
                out.append(f"_Image: {plain(blk.get('title') or blk.get('caption') or '')}_")
            if t in ("table", "chart", "image") and blk.get("caption"):
                out.append(f"_{blk['caption']}_")
            out.append("")
    if doc.get("sources"):
        out.append("## Sources")
        out += [f"- [{s['id']}] {s['title']}" + (f" ({s['origin']})" if s.get("origin") else "") for s in doc["sources"]]
    return "\n".join(out).encode("utf-8"), {"sections": len(doc["sections"])}
