"""Chart spec validation (agents/vizspec.py): the repairs of common LLM mistakes in Vega-Lite, the precise schema
errors, and the rules that must still reject. Each repaired spec is also compiled by Vega-Lite (vl-convert)."""

from __future__ import annotations

import copy

import pytest

from retail_insights_copilot.agents.vizspec import validate_spec

SOURCES = {"D1": ["group", "period", "amount", "share_pct", "status"]}
ROWS = {"D1": [{"group": g, "period": p, "amount": 1000 + 100 * i, "share_pct": 40 + i, "status": "ok"}
               for i, (g, p) in enumerate([("A", 1), ("B", 2), ("C", 3), ("D", 4)])]}
BAR = {"data": {"name": "D1"}, "mark": "bar",
       "encoding": {"x": {"field": "group", "type": "nominal"}, "y": {"field": "share_pct", "type": "quantitative"}}}


def ok(spec: dict) -> dict:
    clean, errors = validate_spec(spec, SOURCES, ROWS)
    assert clean is not None, errors
    compiles(clean)
    return clean


def compiles(spec: dict) -> None:
    """Vega-Lite itself accepts it (the browser renders with the same major version)."""
    vlc = pytest.importorskip("vl_convert")
    s = copy.deepcopy(spec)
    s["data"] = {"values": ROWS["D1"]} if "data" in s else s.get("data")
    for lay in s.get("layer", []):
        if "data" in lay:
            lay["data"] = {"values": ROWS["D1"]}
    s["width"] = 300
    version = max(v for v in vlc.get_vegalite_versions() if v.startswith("6."))
    vlc.vegalite_to_svg(s, vl_version=version)


def test_tool_argument_inside_the_spec_is_moved_out():
    clean = ok({**BAR, "default_view": "table"})
    assert "default_view" not in clean


def test_top_level_mark_next_to_layers_becomes_the_first_layer():
    spec = {**copy.deepcopy(BAR), "layer": [{"mark": "bar"}, {"mark": "rule", "encoding": {"y": {"datum": 42}}}]}
    clean = ok(spec)
    assert "mark" not in clean and "encoding" not in clean
    bars, rule = clean["layer"]
    assert bars["encoding"]["x"]["field"] == "group"
    assert "x" not in rule["encoding"]            # a target line stays full width


def test_text_layer_without_position_gets_the_shared_positions():
    spec = {**copy.deepcopy(BAR), "layer": [{"mark": "text", "encoding": {"text": {"field": "share_pct"}}}]}
    clean = ok(spec)
    text = next(lay for lay in clean["layer"] if lay["mark"] == "text")
    assert text["encoding"]["x"]["field"] == "group" and text["encoding"]["y"]["field"] == "share_pct"


def test_mark_properties_in_encoding_move_to_the_mark():
    spec = {"data": {"name": "D1"}, "layer": [
        BAR, {"mark": "text", "encoding": {"y": {"datum": 42}, "text": {"value": "target"},
                                           "align": {"value": "left"}, "dx": 4}}]}
    clean = ok(spec)
    text = clean["layer"][1]
    assert text["mark"] == {"type": "text", "align": "left", "dx": 4}


def test_pixel_value_becomes_a_datum_and_format_moves_to_the_axis():
    spec = {"data": {"name": "D1"}, "layer": [
        {**{k: v for k, v in BAR.items() if k != "data"},
         "encoding": {**BAR["encoding"], "y": {"field": "share_pct", "type": "quant", "format": ".1f"}}},
        {"mark": "rule", "encoding": {"y": {"value": 42}}}]}
    clean = ok(spec)
    y = clean["layer"][0]["encoding"]["y"]
    assert y["type"] == "quantitative" and y["axis"] == {"format": ".1f"} and "format" not in y
    assert clean["layer"][1]["encoding"]["y"] == {"datum": 42}


def test_tooltip_outside_encoding_and_constant_tooltip_items():
    spec = {**copy.deepcopy(BAR), "tooltip": [{"field": "group"}, {"value": "note"}, {"field": "status"}]}
    clean = ok(spec)
    assert clean["encoding"]["tooltip"] == [{"field": "group"}, {"field": "status"}]


def test_schema_errors_name_the_property_not_the_whole_spec():
    _, errors = validate_spec({**BAR, "encoding": {**BAR["encoding"], "x": {"field": "group", "type": "nominal",
                                                                            "bogus": 1}}}, SOURCES, ROWS)
    assert any("encoding/x" in e and "bogus" in e for e in errors), errors
    assert all("{'$schema'" not in e for e in errors)


@pytest.mark.parametrize("bad, expect", [
    ({**BAR, "data": {"values": [{"group": "A", "share_pct": 1}]}}, "inline"),
    ({**BAR, "encoding": {**BAR["encoding"], "y": {"field": "missing", "type": "quantitative"}}}, "not in the data"),
    ({"data": {"name": "D1"}, "layer": [BAR | {"data": None}, BAR | {"data": None}],
      "resolve": {"scale": {"y": "independent"}}}, "dual y-axes"),
    ({**BAR, "encoding": {**BAR["encoding"], "y": {"field": "amount", "type": "quantitative"},
                          "y2": {"field": "share_pct"}}}, "different scales"),
])
def test_still_rejected(bad, expect):
    clean, errors = validate_spec(bad, SOURCES, ROWS)
    assert clean is None and any(expect in e for e in errors), errors
