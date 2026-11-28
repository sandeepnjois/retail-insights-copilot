"""Validation + sanitising for LLM-authored Vega-Lite specs.

The Visualization Designer agent writes the whole spec (mark, encodings, transforms, layers,
facets). This module enforces what makes that safe and trustworthy:
  * valid Vega-Lite v6 (JSON schema, same version the browser renders with)
  * grounded: data only BY NAME, referencing a data source of this turn (e.g. {"name": "D1"}).
    Inline `values`, `url` loading and `datasets` are rejected, so the model can't type numbers
    or pull outside data. The real rows are attached at render time.
  * fields used in encodings exist in the source (or are produced by a transform)
  * one y-axis (no independent y scales), presentation left to the app theme
"""

from __future__ import annotations

import copy
from functools import lru_cache
from typing import Any

import jsonschema
from altair.vegalite.v6.schema import load_schema

SCHEMA_URL = "https://vega.github.io/schema/vega-lite/v6.json"
STRIP_TOP = ("config", "background", "padding", "datasets", "usermeta", "$schema")


@lru_cache
def _validator() -> jsonschema.Draft7Validator:
    return jsonschema.Draft7Validator(load_schema())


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

    # Position constants must be in data space: {"datum": 100}, not {"value": 100} (= 100 pixels)
    for path, node in _walk(s):
        enc = node.get("encoding")
        if isinstance(enc, dict):
            for ch in ("x", "y", "x2", "y2"):
                e = enc.get(ch)
                if isinstance(e, dict) and isinstance(e.get("value"), (int, float)) and "field" not in e:
                    errors.append(f"{path}.encoding.{ch}: \"value\": {e['value']} is a PIXEL position. For a target "
                                  f"line at {e['value']} in data units use {{\"datum\": {e['value']}}}.")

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
    schema_errors = sorted(_validator().iter_errors(s), key=lambda e: len(list(e.absolute_path)))
    if schema_errors:
        best = jsonschema.exceptions.best_match(schema_errors)
        where = "/".join(str(p) for p in best.absolute_path) or "(root)"
        errors.append(f"Not valid Vega-Lite v6 at {where}: {best.message[:300]}")
    return (None if errors else s), errors[:6]
