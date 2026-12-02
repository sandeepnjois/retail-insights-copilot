"""Generated outputs (outputs/): material from a conversation, spec checks, and every renderer. No services needed:
files are rendered in memory and opened again with the Office / PDF / image libraries."""

from __future__ import annotations

import csv
import io

import pytest
from docx import Document
from openpyxl import load_workbook
from PIL import Image
from pptx import Presentation

from retail_insights_copilot.outputs.brand import Brand
from retail_insights_copilot.outputs.material import MaterialBuilder
from retail_insights_copilot.outputs.model import Block, DeckSpec, DocumentSpec, InfographicSpec, Kpi, Section, Slide
from retail_insights_copilot.outputs.studio import SpecRejected, Studio
from retail_insights_copilot.outputs.validate import Grounding

ROWS = [{"store_id": "S101", "store_name": "North", "net_sales": 1448865.86, "value": 95.4, "status": "RED"},
        {"store_id": "S102", "store_name": "East", "net_sales": 1287357.43, "value": 102.1, "status": "GREEN"},
        {"store_id": "S103", "store_name": "South", "net_sales": 623067.8, "value": 96.7, "status": "RED"}]
CHART = {"type": "chart", "id": "C1", "format": "vega-lite", "title": "% of plan by store", "source_ids": ["D1"],
         "spec": {"data": {"name": "D1"}, "mark": "bar",
                  "encoding": {"x": {"field": "store_name", "type": "nominal"},
                               "y": {"field": "value", "type": "quantitative"}}}}


def turn(answer: str, rows=ROWS, cid="D1", title="Net sales vs plan", charts=()):
    return [{"role": "user", "content": [{"type": "text", "text": "How did sales do?"}]},
            {"role": "assistant", "content": [
                {"type": "text", "text": answer},
                {"type": "citation", "id": cid, "kind": "kpi", "kpi_code": title, "params": {}, "title": title,
                 "tables": ["tenant.fact"], "result": {"columns": list(rows[0]), "rows": rows}},
                *charts]}]


@pytest.fixture
def studio() -> Studio:
    mb = MaterialBuilder("Q3 review")
    mb.add_messages(turn("Sales reached **97.5% of plan** [D1]; East beat plan at 102.1% [D1].", charts=[CHART]))
    return Studio(mb.build(), Brand(name="Test Co"))


# -- material -------------------------------------------------------------------------------------------------
def test_sources_are_renumbered_across_turns_and_deduplicated():
    other = [{"store_id": "S101", "units": 5}]
    mb = MaterialBuilder()
    mb.add_messages(turn("A [D1]") + turn("B [D1]", rows=other, title="Units") + turn("C [D1]"))
    m = mb.build()
    assert list(m.sources) == ["D1", "D2"]                       # the 3rd turn's D1 is the 1st turn's source
    assert [e.answer for e in m.exchanges] == ["A [D1]", "B [D2]", "C [D1]"]


def test_charts_keep_their_spec_with_data_renamed():
    mb = MaterialBuilder()
    mb.add_messages(turn("x [D1]", rows=[{"a": 1}], title="Other") + turn("y [D1]", charts=[CHART]))
    c = mb.build().charts["C1"]
    assert c.source_ids == ["D2"] and c.spec["data"] == {"name": "D2"}


def test_this_turns_staged_sources_join_the_material():
    mb = MaterialBuilder()
    mb.add_messages([{"role": "user", "content": [{"type": "text", "text": "Export sales"}]}])
    mb.add_staged({"citations": turn("")[1]["content"][1:], "charts": []})
    m = mb.build()
    assert "D1" in m.sources and m.exchanges[-1].question == "Export sales"


# -- checks ---------------------------------------------------------------------------------------------------
def test_grounding_accepts_seen_numbers_in_their_usual_forms():
    g = Grounding([1448865.86, 95.4, 0.975, 2017])
    assert g.ok("reached 95.4% and 97.5% of plan, $1.4M in sales, 2,017 units, $1,448,865.86") == []
    assert g.ok("3 stores in week 31 of FY2026, Section 5.4") == []        # small counts, ids and years are exempt
    assert g.ok("grew 13.7% to $4.2M") == ["13.7%", "$4.2M"]


def test_invented_numbers_and_unknown_references_are_rejected(studio):
    bad = DocumentSpec(title="x", summary="Sales grew 13.7% [D9]", sections=[Section(blocks=[
        Block(type="table", source_id="D1", columns=["nope"]), Block(type="chart", chart_id="C7")])])
    with pytest.raises(SpecRejected) as e:
        studio.document(bad, ["docx"])
    msg = str(e.value)
    assert "[D9]" in msg and "13.7%" in msg and "nope" in msg and "C7" in msg


def test_unsupported_numbers_are_allowed_after_two_attempts_and_flagged(studio):
    spec = DocumentSpec(title="x", summary="Sales grew 13.7% [D1]")
    with pytest.raises(SpecRejected):
        studio.document(spec, ["md"], attempt=1)
    f = studio.document(spec, ["md"], attempt=2)[0]
    assert f.meta["unverified_numbers"] == ["summary: '13.7%'"]


# -- renderers ------------------------------------------------------------------------------------------------
def doc_spec() -> DocumentSpec:
    return DocumentSpec(title="Q3 review", subtitle="All stores", summary="Sales reached **97.5% of plan** [D1].",
                        sections=[Section(heading="Results", blocks=[
                            Block(type="kpis", kpis=[Kpi(label="vs plan", value="97.5%", source_id="D1", status="bad")]),
                            Block(type="chart", chart="column", source_id="D1", x="store_name", y=["value"]),
                            Block(type="chart", chart_id="C1"),
                            Block(type="table", source_id="D1", columns=["store_name", "value"], labels={"value": "% of plan"}),
                            Block(type="bullets", items=["East beat plan at 102.1% [D1]"]),
                            Block(type="callout", tone="warn", text="Two stores are RED.")])])


def test_document_renders_docx_pdf_and_markdown(studio):
    files = {f.format: f for f in studio.document(doc_spec(), ["docx", "pdf", "md"])}
    text = "\n".join(p.text for p in Document(io.BytesIO(files["docx"].data)).paragraphs)
    assert "Q3 review" in text and "Sources" in text and "[D1] Net sales vs plan" in text
    assert files["pdf"].data.startswith(b"%PDF") and files["pdf"].meta["pages"] >= 1
    md = files["md"].data.decode()
    assert "| Store name | % of plan |" in md and "| East | 102.1 |" in md
    assert files["docx"].source_ids == ["D1"] and files["docx"].filename == "Q3 review.docx"


def test_deck_has_native_charts_notes_and_source_footers(studio):
    deck = DeckSpec(title="Q3", slides=[
        Slide(layout="title", title="Q3 review"),
        Slide(title="Sales reached 97.5% of plan", notes="Lead with the miss.", blocks=[
            Block(type="kpis", kpis=[Kpi(label="vs plan", value="97.5%", source_id="D1")]),
            Block(type="chart", chart="bar", source_id="D1", x="store_name", y=["value"])]),
        Slide(layout="two_column", title="Detail", blocks=[
            Block(type="bullets", items=["East beat plan"]), Block(type="chart", chart_id="C1")])])
    f = studio.deck(deck)
    prs = Presentation(io.BytesIO(f.data))
    assert f.meta["slides"] == len(prs.slides) == 3
    s2 = prs.slides[1]
    assert any(sh.has_chart for sh in s2.shapes)                              # native, editable chart
    assert s2.notes_slide.notes_text_frame.text == "Lead with the miss."
    assert any("Sources: [D1]" in sh.text_frame.text for sh in s2.shapes if sh.has_text_frame)
    assert any(sh.shape_type == 13 for sh in prs.slides[2].shapes)            # reused chart: picture


def test_deck_limits_are_enforced(studio):
    with pytest.raises(SpecRejected, match="at most 3 blocks"):
        studio.deck(DeckSpec(title="x", slides=[Slide(title="t", blocks=[Block(type="paragraph", text="a")] * 4)]))


def test_data_exports_xlsx_and_csv(studio):
    x = studio.data(["D1"], "xlsx")[0]
    wb = load_workbook(io.BytesIO(x.data))
    assert wb.sheetnames[0] == "About" and wb.worksheets[1]["B3"].value == "East"
    assert wb.worksheets[1]["D3"].value == 102.1                            # typed numbers, not text
    c = studio.data(["D1"], "csv")[0]
    rows = list(csv.DictReader(io.StringIO(c.data.decode("utf-8-sig"))))
    assert rows[1]["store_name"] == "East" and len(rows) == 3
    with pytest.raises(SpecRejected, match="unknown"):
        studio.data(["D5"], "xlsx")


def test_infographic_renders_a_png(studio):
    g = InfographicSpec(title="Q3 at a glance", kpis=[Kpi(label="vs plan", value="97.5%", source_id="D1")],
                        chart=Block(type="chart", chart_id="C1"), takeaways=["East beat plan [D1]"])
    f = studio.infographic(g)
    im = Image.open(io.BytesIO(f.data))
    assert f.kind == "infographic" and im.format == "PNG" and im.size[0] == 1080


def test_kpi_tiles_hold_a_number_not_a_name(studio):
    g = InfographicSpec(title="Q3", kpis=[Kpi(label="Top store", value="East Crossroads", source_id="D1")])
    with pytest.raises(SpecRejected, match="one number"):
        studio.infographic(g)


def test_title_only_content_slides_and_data_free_decks_are_rejected(studio):
    deck = DeckSpec(title="x", slides=[Slide(layout="title", title="Q3"), Slide(title="Sales were below plan"),
                                       Slide(layout="section", title="Next")])
    with pytest.raises(SpecRejected) as e:
        studio.deck(deck)
    assert "slides [2]" in str(e.value) and "none of the conversation's data" in str(e.value)


def test_decks_carry_only_the_blank_layout(studio):
    f = studio.deck(DeckSpec(title="x", slides=[Slide(title="t", blocks=[Block(type="table", source_id="D1")])]))
    assert [lay.name for lay in Presentation(io.BytesIO(f.data)).slide_layouts] == ["Blank"]
