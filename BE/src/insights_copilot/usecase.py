"""The use-case pack: everything domain-specific, kept out of code, prompt templates and the UI.

A pack is a folder, usecases/<USECASE>/ (or USECASE_DIR), holding the client's profile (usecase.yaml), tenant DDL
and data, KPI catalog, knowledge documents, personas, driver trees and eval set. See usecases/README.md.

usecase.yaml has four parts the platform reads:
    context / agents / scope_labels / vocabulary   prompt variables (prompts are generic `{{var}}` templates)
    binding                                         how generic concepts map onto the tenant's data:
        scope      the unit a user's data access is made of (a table, its id / name / group columns, the words
                   used for it); RLS policies in the pack's tenant DDL key on the same id column
        period     the time grain agents count in (a numbered period column, its calendar and the loaded range)
        knowledge  the knowledge documents (folder, file pattern, citation pattern)
        app_db     the app schema's names for its scope columns (the app DB follows the deployment)
        tenant     how the tenant schema is loaded and checked (tables in load order, reconciliation, RLS checks)
        data       what the data agents are told about the schema (instructions, data period, SQL guidance)
    ui                                              product name, labels and theme for the web app (GET /api/usecase)
    outputs                                         brand of generated files

Code never reads a tenant column by name; it asks this module (e.g. `usecase().scope.id`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import cached_property, lru_cache
from pathlib import Path

import yaml

from insights_copilot.config import settings

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def ident(v: str, what: str) -> str:
    """A binding value used as a SQL identifier: plain names only (they are interpolated, never bound)."""
    if not isinstance(v, str) or not _IDENT.match(v):
        raise ValueError(f"usecase binding: {what} must be a plain SQL identifier, got {v!r}")
    return v


class _Blank(dict):
    def __missing__(self, key: str) -> str:
        return ""


@dataclass(frozen=True)
class ScopeBinding:
    """The unit of data access (e.g. a site, a branch, an account): one row per unit in `table`."""
    table: str
    id: str                                   # id column; also the column RLS policies filter on
    name: str                                 # display-name column
    group_id: str = ""                        # optional grouping columns (a region, a division, ...)
    group_name: str = ""
    attributes: tuple[str, ...] = ()          # descriptive columns shown on profile tiles and used as match terms
    unit: str = "item"                        # words: one unit, several units, one group
    units: str = "items"
    group: str = "group"

    def columns_sql(self) -> str:
        """SELECT list that normalises a unit row to id / name / group_id / group_name + attributes."""
        cols = [f"{self.id}::text AS id", f"{self.name}::text AS name",
                f"{self.group_id}::text AS group_id" if self.group_id else "NULL::text AS group_id",
                f"{self.group_name}::text AS group_name" if self.group_name else "NULL::text AS group_name"]
        return ", ".join(cols + [f"{a}" for a in self.attributes if a not in (self.id, self.name)])

    def query(self, schema: str, where_ids: bool = True) -> str:
        """Units of the tenant (optionally `WHERE id = ANY(%s)`), normalised, ordered by id."""
        sql = f"SELECT {self.columns_sql()} FROM {ident(schema, 'schema')}.{self.table}"
        return sql + (f" WHERE {self.id}::text = ANY(%s)" if where_ids else "") + f" ORDER BY {self.id}"


def scope_item(row: dict) -> dict:
    """A unit row (from ScopeBinding.query) as the generic item the platform passes around:
    {id, name, group_id, group_name, attrs: {other columns}}."""
    core = ("id", "name", "group_id", "group_name")
    return {**{k: (str(row[k]) if row.get(k) is not None else None) for k in core},
            "attrs": {k: v for k, v in row.items() if k not in core and v is not None}}


@dataclass(frozen=True)
class PeriodBinding:
    """The numbered time grain (e.g. numbered weeks of a year): period n covers [start + (n-1)*days, +days-1]."""
    column: str = "period"
    name: str = "period"
    names: str = "periods"
    calendar_start: date = date(2000, 1, 1)   # first day of period 1
    days: int = 7
    first: int = 1                            # periods with data
    last: int = 1
    max: int = 53                             # highest valid period number

    def start_of(self, n: int) -> date:
        return self.calendar_start + timedelta(days=(n - 1) * self.days)

    def end_of(self, n: int) -> date:
        return self.start_of(n) + timedelta(days=self.days - 1)

    @property
    def start_date(self) -> date:
        return self.start_of(self.first)

    @property
    def end_date(self) -> date:
        return self.end_of(self.last)


@dataclass(frozen=True)
class KnowledgeBinding:
    folder: str = "knowledge"                 # inside the pack
    pattern: str = "*.md"                     # documents (markdown with YAML front matter: doc_id, title, ...)
    reference_regex: str = ""                 # how answers cite a document, e.g. "DOC-[0-9]+" (FE italic refs)


@dataclass(frozen=True)
class AppColumns:
    """Column names in the app schema (BE/db/app) that hold scope data: they follow the deployment's app DB."""
    scope: str = "scope_id"                   # user_data_access / kpi_thresholds / v_user_kpi_targets: a unit id
    group: str = "scope_group"                # user_data_access: the unit's group id
    knowledge_refs: str = "knowledge_refs"    # kpi_definitions: knowledge documents a KPI refers to


@dataclass(frozen=True)
class UseCase:
    raw: dict
    path: Path                                # usecase.yaml
    dir: Path = field(default=Path("."))      # the pack folder

    @property
    def name(self) -> str:
        return self.dir.name

    def file(self, *parts: str) -> Path:
        """A path inside the pack."""
        return self.dir.joinpath(*parts)

    # ---- prompt variables ------------------------------------------------------------------------------------
    @property
    def context(self) -> dict[str, str]:
        """Variables every prompt can use (the binding's words are added as scope_unit, period_name, ...)."""
        s, p = self.scope, self.period
        words = {"scope_unit": s.units, "scope_unit_singular": s.unit, "scope_group": s.group,
                 "period_name": p.name, "period_names": p.names}
        return {**words, **{k: _text(v) for k, v in (self.raw.get("context") or {}).items()}}

    def agent_vars(self, key: str) -> dict[str, str]:
        """Variables for one agent's prompt (the `card` is not a prompt variable)."""
        return {k: _text(v) for k, v in (self.raw.get("agents", {}).get(key) or {}).items() if k != "card"}

    def all_agent_vars(self) -> dict[str, dict[str, str]]:
        return {k: self.agent_vars(k) for k in self.raw.get("agents", {})}

    def card(self, key: str) -> dict:
        return (self.raw.get("agents", {}).get(key) or {}).get("card") or {}

    def scope_label(self, items: list[dict]) -> str:
        """{{data_scope}}: how this user's data access is described in prompts. Template fields: id, name, group_id,
        group_name, the unit's attribute columns, ids (comma list), count, unit / units / group (the words)."""
        if not items:
            return "no data"
        labels = self.raw.get("scope_labels") or {}
        first = items[0]
        fields = _Blank({**(first.get("attrs") or {}), **{k: first.get(k) or "" for k in ("id", "name", "group_id",
                         "group_name")}, "ids": ", ".join(i["id"] for i in items), "count": len(items),
                         "unit": self.scope.unit, "units": self.scope.units, "group": self.scope.group})
        tpl = labels.get("single" if len(items) == 1 else "multiple") or "{ids}"
        return tpl.format_map(fields).strip()

    @property
    def vocabulary(self) -> dict[str, list[str]]:
        v = self.raw.get("vocabulary") or {}
        return {"metrics": list(v.get("metrics") or []), "words": list(v.get("words") or [])}

    @property
    def vocabulary_sources(self) -> list[dict]:
        """Tenant columns whose values inline completion offers: [{table, columns: {column: weight}, kind}]
        (`columns` may also be a list, all weighted 5)."""
        out = []
        for s in (self.raw.get("vocabulary") or {}).get("sources") or []:
            cols = s.get("columns") or {}
            cols = cols if isinstance(cols, dict) else {c: 5 for c in cols}
            out.append({"table": ident(s["table"], "vocabulary.sources.table"),
                        "columns": {ident(c, "vocabulary.sources.columns"): int(w) for c, w in cols.items()},
                        "kind": str(s.get("kind", "term"))})
        return out

    # ---- binding ---------------------------------------------------------------------------------------------
    @property
    def binding(self) -> dict:
        return self.raw.get("binding") or {}

    @cached_property
    def scope(self) -> ScopeBinding:
        b = self.binding.get("scope") or {}
        if not b:
            raise ValueError(f"{self.path}: binding.scope is required (the unit a user's data access is made of)")
        words = b.get("words") or {}
        return ScopeBinding(
            table=ident(b["table"], "scope.table"), id=ident(b["id"], "scope.id"), name=ident(b["name"], "scope.name"),
            group_id=ident(b["group_id"], "scope.group_id") if b.get("group_id") else "",
            group_name=ident(b["group_name"], "scope.group_name") if b.get("group_name") else "",
            attributes=tuple(ident(a, "scope.attributes") for a in b.get("attributes") or []),
            unit=words.get("unit", "item"), units=words.get("units", "items"), group=words.get("group", "group"))

    @cached_property
    def period(self) -> PeriodBinding:
        b = self.binding.get("period") or {}
        if not b:
            return PeriodBinding()
        cal, data = b.get("calendar") or {}, b.get("data") or {}
        return PeriodBinding(column=ident(b.get("column", "period"), "period.column"), name=b.get("name", "period"),
                             names=b.get("names") or f"{b.get('name', 'period')}s",
                             calendar_start=_date(cal.get("start", "2000-01-01")), days=int(cal.get("days", 7)),
                             first=int(data.get("first", 1)), last=int(data.get("last", 1)),
                             max=int(cal.get("max", 53)))

    @cached_property
    def knowledge(self) -> KnowledgeBinding:
        b = self.binding.get("knowledge") or {}
        return KnowledgeBinding(folder=b.get("folder", "knowledge"), pattern=b.get("pattern", "*.md"),
                                reference_regex=b.get("reference_regex", ""))

    @cached_property
    def app_columns(self) -> AppColumns:
        b = self.binding.get("app_db") or {}
        return AppColumns(scope=ident(b.get("scope_column", "scope_id"), "app_db.scope_column"),
                          group=ident(b.get("group_column", "scope_group"), "app_db.group_column"),
                          knowledge_refs=ident(b.get("knowledge_refs_column", "knowledge_refs"),
                                               "app_db.knowledge_refs_column"))

    @property
    def tenant(self) -> dict:
        """Tenant load: {ddl: [files], data: folder, tables: [load order], checks: {name: sql = 0}, rls_checks: [...]}"""
        return self.binding.get("tenant") or {}

    @property
    def data(self) -> dict:
        """What the data agents are told: {instructions, data_period: {...}, guidance: [...]}"""
        return self.binding.get("data") or {}

    @property
    def terms(self) -> dict[str, str]:
        """Words for tool descriptions (`{units}`, `{period}`, ... in MCP docstrings)."""
        s, p, c = self.scope, self.period, self.raw.get("context") or {}
        return {"unit": s.unit, "units": s.units, "group": s.group, "scope_id": s.id,
                "period": p.name, "periods": p.names, "period_column": p.column,
                "first_period": str(p.first), "last_period": str(p.last),
                "start_date": p.start_date.isoformat(), "end_date": p.end_date.isoformat(),
                "knowledge": str(c.get("knowledge_name", "knowledge documents")),
                "knowledge_short": str(c.get("knowledge_short", "document"))}

    def describe(self, text: str) -> str:
        """Fill `{unit}`, `{units}`, `{period}`, ... and `{example:<key>}` (binding.data.examples) in a description
        for the LLM (other braces are left alone; an example the pack doesn't give becomes '...')."""
        for k, v in self.terms.items():
            text = text.replace("{" + k + "}", v)
        for k, v in (self.data.get("examples") or {}).items():
            text = text.replace("{example:" + k + "}", str(v))
        return re.sub(r"\{example:[a-z_]+\}", "...", text)

    # ---- web app ---------------------------------------------------------------------------------------------
    @property
    def ui(self) -> dict:
        """What the web app needs before and after sign-in (no secrets): names, words, labels, theme."""
        u, s, c = dict(self.raw.get("ui") or {}), self.scope, self.raw.get("context") or {}
        u.setdefault("app_name", c.get("assistant_name", "Insights Copilot"))
        u.setdefault("organization", (self.raw.get("outputs") or {}).get("brand", {}).get("name", ""))
        return {**u, "words": {"unit": s.unit, "units": s.units, "group": s.group,
                               "period": self.period.name, "periods": self.period.names,
                               "knowledge": c.get("knowledge_name", "knowledge documents"),
                               "knowledge_short": c.get("knowledge_short", "document")},
                "reference_regex": self.knowledge.reference_regex}

    @property
    def currency_symbol(self) -> str:
        """How money is written in generated text (ui.currency_symbol; the web app formats from ui.currency)."""
        return str((self.raw.get("ui") or {}).get("currency_symbol", "$"))

    @property
    def speech(self) -> list[dict]:
        """Read-aloud rewrites: [{pattern (regex), say (replacement)}], e.g. how document ids are pronounced."""
        return [{"pattern": str(r["pattern"]), "say": str(r["say"])} for r in self.raw.get("speech") or []]

    @property
    def acronyms(self) -> set[str]:
        """Column-name parts shown in capitals (the pack's ui.acronyms)."""
        return {str(a).lower() for a in (self.raw.get("ui") or {}).get("acronyms") or []}

    @property
    def leak_terms(self) -> list[str]:
        """Words of this use case that must never appear in platform code (tests/test_usecase_agnostic.py)."""
        return [str(t) for t in self.raw.get("leak_terms") or []]


def _text(v) -> str:
    if isinstance(v, list):
        return "\n".join(f"- {x}" for x in v)
    return "" if v is None else str(v).strip()


def _date(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def load(pack_dir: Path) -> UseCase:
    path = pack_dir / "usecase.yaml"
    return UseCase(raw=yaml.safe_load(path.read_text()) or {}, path=path, dir=pack_dir)


@lru_cache
def usecase() -> UseCase:
    return load(settings().usecase_dir)
