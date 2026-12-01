"""Verified query templates: parameter specs, checks and rendering.

A template is one SELECT with `:name` placeholders, e.g.

    SELECT fiscal_week, SUM(net_sales) AS net_sales FROM fact_store_daily
    WHERE store_id = :store_id AND fiscal_week BETWEEN :first_week AND :last_week GROUP BY 1 ORDER BY 1

Rendering never pastes text into SQL. Each value is checked against its parameter type and inserted as a typed
SQL literal node (sqlglot), then the whole statement goes through the same SQL guard as agent-written SQL, and
runs under the user's row-level security. A list parameter (`text_list`) may be used as `IN (:stores)` or
`= ANY(:stores)` (the latter only where the analytics store's dialect has arrays).

Templates are SQL for the analytics store (ports/analytics.py): they are parsed, rendered and fingerprinted in its
dialect.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import sqlglot
from sqlglot import exp

from retail_insights_copilot.infrastructure import infra
from retail_insights_copilot.security.sql_guard import SqlRejected, check_sql

PARAM_TYPES = ("text", "integer", "number", "date", "text_list")
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_TEXT = 200
MAX_LIST = 50


class TemplateError(ValueError):
    """A problem with a template or a parameter value, written for the reader (admin or agent)."""


@dataclass(frozen=True)
class Param:
    name: str
    type: str
    description: str = ""
    default: Any = None

    def to_dict(self) -> dict:
        return {"name": self.name, "type": self.type, "description": self.description, "default": self.default}


@dataclass
class TemplateCheck:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    placeholders: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "errors": self.errors, "warnings": self.warnings, "tables": self.tables,
                "placeholders": self.placeholders}


def parse_params(raw: list[dict] | None) -> list[Param]:
    out, seen = [], set()
    for p in raw or []:
        name = str(p.get("name", "")).strip()
        if not _NAME.match(name):
            raise TemplateError(f"Parameter name '{name}' must be lower_snake_case (letters, digits, _).")
        if name in seen:
            raise TemplateError(f"Parameter '{name}' is defined twice.")
        seen.add(name)
        ptype = str(p.get("type", "text"))
        if ptype not in PARAM_TYPES:
            raise TemplateError(f"Parameter '{name}' has unknown type '{ptype}' (use one of {', '.join(PARAM_TYPES)}).")
        param = Param(name, ptype, str(p.get("description") or "").strip())
        default = p.get("default")
        if default not in (None, "", []):
            param = Param(name, ptype, param.description, coerce(param, default))
        out.append(param)
    return out


def coerce(p: Param, value: Any) -> Any:
    """A value of the parameter's type, or TemplateError."""
    try:
        if p.type == "integer":
            if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
                raise ValueError
            return int(str(value).strip())
        if p.type == "number":
            if isinstance(value, bool):
                raise ValueError
            return float(str(value).strip())
        if p.type == "date":
            return date.fromisoformat(str(value).strip()[:10]).isoformat()
        if p.type == "text_list":
            items = value if isinstance(value, list) else [v for v in str(value).split(",")]
            items = [str(v).strip() for v in items if str(v).strip()]
            if not items or len(items) > MAX_LIST or any(len(v) > MAX_TEXT for v in items):
                raise ValueError
            return items
        text = str(value).strip()
        if not text or len(text) > MAX_TEXT:
            raise ValueError
        return text
    except (TypeError, ValueError):
        expect = {"integer": "a whole number", "number": "a number", "date": "a date (YYYY-MM-DD)",
                  "text_list": f"a list of 1-{MAX_LIST} values", "text": f"text (1-{MAX_TEXT} characters)"}[p.type]
        raise TemplateError(f"Parameter '{p.name}' must be {expect}; got {value!r}.") from None


def _dialect() -> str:
    return infra().analytics.dialect


def _parse(sql_template: str) -> exp.Expression:
    text = sql_template.strip().rstrip(";").strip()
    try:
        tree = sqlglot.parse_one(text, read=_dialect())
    except sqlglot.errors.ParseError as e:
        raise TemplateError(f"Could not parse the SQL: {str(e).splitlines()[0]}") from e
    if tree is None:
        raise TemplateError("Empty query.")
    return tree


def placeholders(sql_template: str) -> list[str]:
    return list(dict.fromkeys(p.name for p in _parse(sql_template).find_all(exp.Placeholder) if p.name))


def check_template(sql_template: str, params: list[Param], allowed_tables: set[str],
                   store_ids: set[str] | None = None) -> TemplateCheck:
    """Everything that must hold before a template can be approved (errors) or should be looked at (warnings)."""
    c = TemplateCheck(ok=False)
    try:
        tree = _parse(sql_template)
    except TemplateError as e:
        c.errors.append(str(e))
        return c
    nodes = list(tree.find_all(exp.Placeholder))
    if any(not n.name for n in nodes):
        c.errors.append("Use named parameters (:store_id), not positional ones (?).")
    c.placeholders = list(dict.fromkeys(n.name for n in nodes if n.name))
    by_name = {p.name: p for p in params}
    for name in c.placeholders:
        if name not in by_name:
            c.errors.append(f"The SQL uses :{name} but no parameter '{name}' is defined.")
    for p in params:
        if p.name not in c.placeholders:
            c.errors.append(f"Parameter '{p.name}' is defined but the SQL never uses :{p.name}.")
    for n in nodes:
        p = by_name.get(n.name)
        if p and p.type == "text_list" and not (isinstance(n.parent, exp.In) or _in_any(n)):
            c.errors.append(f"List parameter :{p.name} can only be used as IN (:{p.name}) or = ANY(:{p.name}).")
        if p and p.type != "text_list" and _in_any(n):
            c.errors.append(f"= ANY(:{p.name}) needs a list parameter; '{p.name}' is {p.type}.")
    if not c.errors:     # the guard sees a version with sample values, i.e. exactly what will run
        try:
            checked = check_sql(render(sql_template, params, {p.name: _sample(p) for p in params}), allowed_tables,
                                infra().analytics)
            c.tables = checked.tables
        except TemplateError as e:
            c.errors.append(str(e))
        except SqlRejected as e:
            c.errors.append(f"SQL guard: {e}")
    if store_ids:
        hard = sorted({lit.this for lit in tree.find_all(exp.Literal) if lit.is_string and lit.this in store_ids})
        if hard:
            c.warnings.append(f"Hard-coded store id{'s' if len(hard) > 1 else ''} {', '.join(hard)}: the query only "
                              "works for users who can see them. Make it a parameter (e.g. :store_id) or drop the "
                              "filter (row-level security already limits rows to the user's stores).")
    if not params:
        c.warnings.append("No parameters: the query answers exactly one question (fixed store, period and filters).")
    c.ok = not c.errors
    return c


def _in_any(n: exp.Expression) -> bool:
    """Inside = ANY(...), allowing brackets and casts in between: ANY(:ids), ANY(:ids::text[]), ANY(CAST(:ids AS text[]))."""
    parent = n.parent
    while isinstance(parent, (exp.Paren, exp.Cast)):
        parent = parent.parent
    return isinstance(parent, exp.Any)


def _sample(p: Param) -> Any:
    if p.default is not None:
        return p.default
    return {"integer": 1, "number": 1.0, "date": "2026-01-01", "text_list": ["x"], "text": "x"}[p.type]


def _literal(p: Param, v: Any) -> exp.Expression:
    if p.type in ("integer", "number"):
        return exp.Literal.number(v)
    if p.type == "date":
        return exp.Cast(this=exp.Literal.string(v), to=exp.DataType.build("date"))
    return exp.Literal.string(v)


def resolve_values(params: list[Param], values: dict[str, Any] | None) -> dict[str, Any]:
    """Typed values for every parameter: given values, else defaults. Unknown or missing names are errors."""
    values = dict(values or {})
    names = {p.name for p in params}
    if unknown := [k for k in values if k not in names]:
        raise TemplateError(f"Unknown parameter{'s' if len(unknown) > 1 else ''}: {', '.join(unknown)}. "
                            f"This query takes: {', '.join(sorted(names)) or 'no parameters'}.")
    out = {}
    for p in params:
        v = values.get(p.name)
        if v in (None, "", []):
            if p.default is None:
                raise TemplateError(f"Missing parameter '{p.name}' ({p.type}): {p.description or 'no default'}.")
            v = p.default
        out[p.name] = coerce(p, v)
    return out


def render(sql_template: str, params: list[Param], values: dict[str, Any]) -> str:
    """The template with every :name replaced by its value as a typed SQL literal (in the store's dialect)."""
    tree = _parse(sql_template)
    by_name = {p.name: p for p in params}
    for node in list(tree.find_all(exp.Placeholder)):
        p = by_name.get(node.name)
        if p is None:
            raise TemplateError(f"The SQL uses :{node.name} but no parameter '{node.name}' is defined.")
        v = coerce(p, values[p.name]) if p.name in values else None
        if v is None:
            raise TemplateError(f"Missing parameter '{p.name}'.")
        if p.type == "text_list":
            literals = [exp.Literal.string(x) for x in v]
            parent = node.parent
            if isinstance(parent, exp.In):
                if parent.args.get("field") is node:          # IN :ids (no brackets) -> IN ('a', 'b')
                    parent.set("field", None)
                    parent.set("expressions", literals)
                else:                                         # IN (:ids) or IN ('x', :ids)
                    items = []
                    for e in parent.expressions:
                        items.extend(literals if e is node else [e])
                    parent.set("expressions", items)
            else:
                node.replace(exp.Array(expressions=literals))
        else:
            node.replace(_literal(p, v))
    if left := [n.name or "?" for n in tree.find_all(exp.Placeholder)]:       # never send an unfilled parameter
        raise TemplateError(f"Parameter :{left[0]} is used in a way that can't be filled in; "
                            "write lists as IN (:name) or = ANY(:name).")
    return tree.sql(dialect=_dialect(), pretty=True)


def fingerprint(sql_text: str) -> str:
    """Same query, however it was spaced or cased: md5 of the normalised SQL."""
    try:
        d = _dialect()
        norm = sqlglot.parse_one(sql_text.strip().rstrip(";"), read=d).sql(dialect=d, normalize=True)
    except Exception:  # noqa: BLE001 - unparseable text still gets a stable fingerprint
        norm = " ".join(sql_text.lower().split())
    return hashlib.md5(norm.encode()).hexdigest()


def describe_params(params: list[Param]) -> str:
    """One line for agents and admins: `store_id text = 'S101' (the store)`."""
    parts = []
    for p in params:
        d = f" = {p.default!r}" if p.default is not None else " (required)"
        parts.append(f"{p.name} {p.type}{d}" + (f": {p.description}" if p.description else ""))
    return "; ".join(parts) or "none"
