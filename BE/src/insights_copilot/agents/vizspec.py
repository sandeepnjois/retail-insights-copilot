"""Validation + sanitising for LLM-authored Vega-Lite specs.

The Visualization Designer agent writes the whole spec (mark, encodings, transforms, layers,
facets). This module enforces what makes that safe and trustworthy:
  * valid Vega-Lite v6 (JSON schema, same version the browser renders with)
  * grounded: data only BY NAME, referencing a data source of this turn (e.g. {"name": "D1"}).
    Inline `values`, `url` loading and `datasets` are rejected, so the model can't type numbers
    or pull outside data. The real rows are attached at render time.
  * fields used in encodings exist in the source (or are produced by a transform)
  * one y-axis (no independent y scales), presentation left to the app theme

Before validating, `repair` fixes the common, unambiguous mistakes LLMs make in Vega-Lite, using the Vega-Lite
schema itself (which properties are channels, which are mark properties): submit_chart arguments put inside the
spec, pixel `value`s used for data positions, mark properties placed in `encoding`, `format` on a position channel
instead of its axis, a tooltip outside `encoding`, abbreviated field types. A spec that is still invalid gets the
precise leaf errors (property and path), not "invalid at (root)", so one revision fixes it.
"""

from __future__ import annotations

import copy
import json
from functools import lru_cache
from typing import Any

import jsonschema
from altair.vegalite.v6.schema import load_schema

SCHEMA_URL = "https://vega.github.io/schema/vega-lite/v6.json"
STRIP_TOP = ("config", "background", "padding", "datasets", "usermeta", "$schema")
TOOL_ARGS = ("default_view",)            # submit_chart arguments that models put inside the spec
POSITION = ("x", "y", "x2", "y2")
LEGEND_CHANNELS = ("color", "fill", "stroke", "opacity", "size", "shape", "strokeDash")
TYPE_ALIASES = {"quant": "quantitative", "q": "quantitative", "number": "quantitative", "numeric": "quantitative",
                "nom": "nominal", "n": "nominal", "categorical": "nominal", "category": "nominal", "string": "nominal",
                "ord": "ordinal", "o": "ordinal", "temp": "temporal", "t": "temporal", "time": "temporal",
                "date": "temporal", "datetime": "temporal"}
TYPES = {"quantitative", "nominal", "ordinal", "temporal", "geojson"}
# the top-level definition a spec is validated against, by its structural key (first match wins)
STRUCTURE = (("layer", "TopLevelLayerSpec"), ("facet", "TopLevelFacetSpec"), ("repeat", "TopLevelRepeatSpec"),
             ("concat", "TopLevelConcatSpec"), ("hconcat", "TopLevelHConcatSpec"),
             ("vconcat", "TopLevelVConcatSpec"), ("mark", "TopLevelUnitSpec"))


@lru_cache
def _schema() -> dict:
    return load_schema()


@lru_cache
def _validator(definition: str | None = None) -> jsonschema.Draft7Validator:
    s = _schema()
    return jsonschema.Draft7Validator({**s, "$ref": f"#/definitions/{definition}"} if definition else s)


@lru_cache
def _channels() -> frozenset[str]:
    d = _schema()["definitions"]
    return frozenset(d.get("FacetedEncoding", d.get("Encoding", {})).get("properties", {}))


@lru_cache
def _mark_props() -> frozenset[str]:
    return frozenset(_schema()["definitions"].get("MarkDef", {}).get("properties", {}))


def _walk(node: Any, path: str = ""):
    if isinstance(node, dict):
        yield path, node
        for k, v in node.items():
            yield from _walk(v, f"{path}.{k}" if path else k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, f"{path}[{i}]")


def _derived_fields(spec: dict) -> set[str]:
    """Field names created by transforms (calculate/aggregate/window/fold/... `as`)."""
    out: set[str] = set()
    for _, node in _walk(spec):
        if "fold" in node:
            out |= {"key", "value"}
        if "as" in node:
            a = node["as"]
            out |= set(a) if isinstance(a, list) else {a} if isinstance(a, str) else set()
        for agg in node.get("aggregate", []) if isinstance(node.get("aggregate"), list) else []:
            if isinstance(agg, dict) and isinstance(agg.get("as"), str):
                out.add(agg["as"])
    return out


def _mark_type(m: Any) -> str | None:
    return m if isinstance(m, str) else m.get("type") if isinstance(m, dict) else None


def _split_layer_mark(node: dict) -> bool:
    """A view with a `mark` next to its `layer` list (invalid) means "main chart + annotation layers": make the main
    mark an explicit first layer (or merge it into a layer of the same mark type), and give annotation layers the
    shared position channels only when they have no position of their own (a rule at a datum stays full width, a
    text label without x/y sits on the main chart's positions)."""
    if not (isinstance(node.get("layer"), list) and "mark" in node):
        return False
    mark, enc = node.pop("mark"), node.pop("encoding", None) or {}
    main_type = _mark_type(mark)
    layers = [lay for lay in node["layer"] if isinstance(lay, dict)]
    same = next((lay for lay in layers if _mark_type(lay.get("mark")) == main_type), None)
    if same is not None:
        same["encoding"] = {**enc, **(same.get("encoding") or {})}
        if isinstance(mark, dict) and isinstance(same.get("mark"), str):
            same["mark"] = mark
    else:
        layers.insert(0, {"mark": mark, **({"encoding": dict(enc)} if enc else {})})
        same = layers[0]
    positions = {k: v for k, v in enc.items() if k in POSITION}
    for lay in layers:
        if lay is same:
            continue
        own = lay.setdefault("encoding", {})
        if not any(k in own for k in POSITION):
            for k, v in positions.items():
                own.setdefault(k, v)
        if not own:
            lay.pop("encoding")
    node["layer"] = layers
    return True


def repair(spec: dict) -> tuple[dict, list[str]]:
    """Fix unambiguous Vega-Lite mistakes in place of rejecting them. Returns (spec, notes on what was changed)."""
    notes: list[str] = []
    for k in TOOL_ARGS:
        if k in spec:
            spec.pop(k)
            notes.append(f"moved {k} out of the spec")
    channels, mark_props = _channels(), _mark_props()
    for path, node in list(_walk(spec)):        # views sent as JSON strings inside a layer / concat list
        for key in ("layer", "concat", "hconcat", "vconcat"):
            if isinstance(node.get(key), list):
                for i, item in enumerate(node[key]):
                    if isinstance(item, str) and item.strip().startswith("{"):
                        try:
                            node[key][i] = json.loads(item)
                            notes.append(f"{path or '(root)'}.{key}[{i}]: parsed a view sent as a JSON string")
                        except json.JSONDecodeError:
                            pass
    for path, node in list(_walk(spec)):
        if _split_layer_mark(node):
            notes.append(f"{path or '(root)'}: moved the top-level mark into the layers")
    for path, node in list(_walk(spec)):
        if "mark" in node and isinstance(node.get("color"), str):    # a literal colour on the view: the theme's job
            node.pop("color")
        enc = node.get("encoding")
        # a tooltip written next to the encoding instead of inside it
        if isinstance(node.get("tooltip"), (list, dict)) and ("mark" in node or isinstance(enc, dict)):
            node.setdefault("encoding", {}).setdefault("tooltip", node.pop("tooltip"))
            enc = node["encoding"]
            notes.append(f"{path or '(root)'}: moved tooltip into encoding")
        if not isinstance(enc, dict):
            continue
        # mark properties (align, baseline, dx, fontSize, ...) written as encoding channels
        misplaced = [k for k in enc if k not in channels and k in mark_props]
        if misplaced and "mark" in node:
            mark = node["mark"] if isinstance(node["mark"], dict) else {"type": node["mark"]}
            for k in misplaced:
                v = enc.pop(k)
                mark.setdefault(k, v.get("value") if isinstance(v, dict) and "value" in v else v)
            node["mark"] = mark
            notes.append(f"{path or '(root)'}: moved {', '.join(misplaced)} from encoding to mark")
        if isinstance(enc.get("tooltip"), list):     # array items must be fields; a constant text can't be one
            kept = [d for d in enc["tooltip"] if not (isinstance(d, dict) and "field" not in d and "value" in d)]
            if len(kept) != len(enc["tooltip"]):
                enc["tooltip"] = kept or None
                if enc["tooltip"] is None:
                    enc.pop("tooltip")
                notes.append(f"{path or '(root)'}.encoding.tooltip: dropped constant items")
        for ch, e in enc.items():
            for d in (e if isinstance(e, list) else [e]):
                if not isinstance(d, dict):
                    continue
                for k in ("format", "formatType", "type"):
                    if k in d and d[k] is None:
                        d.pop(k)
                t = d.get("type")
                if isinstance(t, str) and t not in TYPES and t.lower() in TYPES | set(TYPE_ALIASES):
                    d["type"] = TYPE_ALIASES.get(t.lower(), t.lower())
                    notes.append(f"{path or '(root)'}.encoding.{ch}: type '{t}' -> '{d['type']}'")
                # a constant position in pixels is never what's meant: a target line sits at a data value
                if ch in POSITION and isinstance(d.get("value"), (int, float)) and "field" not in d:
                    d["datum"] = d.pop("value")
                    notes.append(f"{path or '(root)'}.encoding.{ch}: value -> datum {d['datum']}")
                # number formats of axes / legends belong to the axis / legend
                if "format" in d and (ch in POSITION[:2] or ch in LEGEND_CHANNELS):
                    guide = "axis" if ch in POSITION else "legend"
                    if guide not in d or isinstance(d[guide], dict):      # axis: null hides it; leave that
                        d[guide] = {**(d.get(guide) or {}), "format": d.pop("format")}
                        if "formatType" in d:
                            d[guide]["formatType"] = d.pop("formatType")
                        notes.append(f"{path or '(root)'}.encoding.{ch}: format moved to {guide}")
    return spec, notes


def _leaf_errors(err: jsonschema.ValidationError) -> list[jsonschema.ValidationError]:
    """The errors that say what to change. For a union (anyOf / oneOf), follow the alternative that came closest:
    the fewest errors, the deepest ones first."""
    if not err.context:
        return [err]
    branches: dict[int, list] = {}
    for c in err.context:
        branches.setdefault(c.relative_schema_path[0] if c.relative_schema_path else 0, []).append(c)
    best = min(branches.values(), key=lambda cs: (len(cs), -max(len(c.absolute_path) for c in cs)))
    return [leaf for c in best for leaf in _leaf_errors(c)]


def _say(e: jsonschema.ValidationError) -> str:
    where = "/".join(str(p) for p in e.absolute_path) or "(root)"
    if e.validator == "additionalProperties":
        return f"{where}: {e.message.replace('Additional properties are not allowed', 'unknown property')}"
    if e.validator == "enum":
        return f"{where}: {e.instance!r} is not allowed; use one of {', '.join(map(repr, e.validator_value[:8]))}"
    msg = e.message if len(e.message) <= 200 else e.message[:200] + "..."
    return f"{where}: {msg}"


def schema_errors(spec: dict, limit: int = 4) -> list[str]:
    """Vega-Lite schema errors that point at the property to fix (validated against the definition the spec's
    structure asks for: unit, layer, facet, concat, repeat)."""
    definition = next((d for key, d in STRUCTURE if key in spec), None)
    errs = list(_validator(definition).iter_errors(spec))
    if not errs:
        return []
    out: list[str] = []
    for e in sorted(errs, key=lambda e: -len(list(e.absolute_path))):
        for leaf in _leaf_errors(e):
            m = _say(leaf)
            if m not in out:
                out.append(m)
    return [f"Not valid Vega-Lite v6: {m}" for m in out[:limit]]


def _scale_mix(spec: dict, rows: list[dict]) -> str | None:
    """Two quantitative fields on one shared y-axis must have comparable magnitudes (no squashed series)."""
    fields: set[str] = set()
    for _, node in _walk(spec):
        enc = node.get("encoding")
        if isinstance(enc, dict):
            for ch in ("y", "y2"):
                e = enc.get(ch)
                if isinstance(e, dict) and isinstance(e.get("field"), str) and e.get("type", "quantitative") == "quantitative":
                    fields.add(e["field"])
    mags = {}
    for f in fields:
        vals = [abs(float(r[f])) for r in rows if isinstance(r.get(f), (int, float))]
        if vals and max(vals) > 0:
            mags[f] = max(vals)
    if len(mags) >= 2 and max(mags.values()) / min(mags.values()) > 8:
        desc = ", ".join(f"{f} (~{m:,.0f})" for f, m in mags.items())
        return (f"Fields on one y-axis have very different scales: {desc}. The smaller one would be squashed flat. "
                "Plot ONE measure (e.g. the % column), and draw targets as a rule at a constant datum.")
    return None


def validate_spec(spec: dict, sources: dict[str, list[str]],
                  rows: dict[str, list[dict]] | None = None) -> tuple[dict | None, list[str]]:
    """Return (sanitised spec, errors). `sources` maps source id -> column names; `rows` (optional) the data,
    used for data-aware checks."""
    if not isinstance(spec, dict):
        return None, ["The spec must be a JSON object."]
    errors: list[str] = []
    s = copy.deepcopy(spec)
    for k in STRIP_TOP:
        s.pop(k, None)
    s, _ = repair(s)

    # Grounding: every data object is a named reference to a known source
    names: set[str] = set()
    for path, node in _walk(s):
        if "url" in node and isinstance(node.get("url"), str):
            errors.append(f"{path}: loading data from a url is not allowed; use data: {{\"name\": \"<source id>\"}}.")
        if path.endswith("data") or path == "data":
            if "values" in node:
                errors.append(f"{path}: inline `values` are not allowed. Reference a source: {{\"name\": \"D1\"}}.")
            if "name" in node:
                if node["name"] not in sources:
                    errors.append(f"{path}: unknown data source '{node['name']}'. Available: {', '.join(sources)}.")
                names.add(node["name"])
    if not names:
        errors.append("The spec must reference a data source by name, e.g. \"data\": {\"name\": \"D1\"}.")

    # Fields must exist in the referenced sources (or be produced by a transform)
    allowed = set().union(*(sources[n] for n in names if n in sources)) | _derived_fields(s) if names else set()
    for path, node in _walk(s):
        f = node.get("field")
        if isinstance(f, str) and allowed and f not in allowed and "." not in f:
            errors.append(f"{path}: field '{f}' is not in the data. Columns: {', '.join(sorted(allowed))}.")

    # Data-aware: measures sharing the y-axis must be on comparable scales
    if rows and names:
        mix = _scale_mix(s, [r for n in names for r in rows.get(n, [])])
        if mix:
            errors.append(mix)

    # One axis per chart (dataviz rule): no independent y scales
    for path, node in _walk(s):
        if isinstance(node.get("resolve"), dict) and node["resolve"].get("scale", {}).get("y") == "independent":
            errors.append(f"{path}: dual y-axes are not allowed. Use two charts, or facet/repeat instead.")

    # Presentation belongs to the app theme: drop literal colours the model put on marks
    for _, node in _walk(s):
        m = node.get("mark")
        if isinstance(m, dict):
            for k in ("color", "fill", "stroke"):
                if isinstance(m.get(k), str):
                    m.pop(k)

    s = {"$schema": SCHEMA_URL, **s}
    if "facet" not in s and "repeat" not in s and "concat" not in s and "hconcat" not in s and "vconcat" not in s:
        s.setdefault("width", "container")
        s.setdefault("height", 260)
    errors += schema_errors(s)
    return (None if errors else s), errors[:6]
