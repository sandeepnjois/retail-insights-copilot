"""The driver-tree definition: a governed blueprint of how a KPI is diagnosed.

A driver tree captures how an experienced analyst explains a KPI move: which drivers it breaks down into, how
they combine, which operational levers influence each one, which dimensions to segment by, how big a change must
be to matter, and what to look at next. The engine (engine.py) walks it the same way every time.

    tree
     ├─ sources       named datasets: a FROM clause, the period and scope-unit columns, the dimensions to segment by
     ├─ policy        when to follow a branch (share of the parent's change), how deep, what counts as a hotspot
     └─ root node
          ├─ value          the governed measure: {sum} or {num, den, scale}; additive aggregates only (SUM / COUNT)
          ├─ decomposition  how `children` combine into this node (an identity):
          │                   multiplicative  node = Π child^exponent      (LMDI attribution, no residual)
          │                   additive        node = Σ sign · child
          │                   mix_rate        ratio node split along one dimension into a mix and a rate effect
          ├─ children       identity components (each a node)
          ├─ drivers        influence: levers that move this node without an identity (effect positive/negative)
          ├─ segments       dimensions of the node's source to break its change down by
          └─ guidance, knowledge_refs, kpi, material, plan

Definitions are YAML (the use-case pack's driver_trees/*.yaml), stored in app.driver_trees and editable on the admin
screen. Nothing in this module knows about any industry: the domain lives in the definitions, and a source's period and
scope columns default to the pack's binding (binding.period.column, binding.scope.id).
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from insights_copilot.usecase import usecase

KEY = re.compile(r"^[a-z][a-z0-9_]{1,59}$")
_AGG = re.compile(r"\b(SUM|COUNT)\s*\(", re.IGNORECASE)
_NON_ADDITIVE = re.compile(r"\b(AVG|MIN|MAX|MEDIAN|PERCENTILE\w*|STDDEV\w*|VAR\w*|DISTINCT)\b", re.IGNORECASE)
_UNSAFE = re.compile(r";|--|/\*")

Unit = Literal["currency", "count", "percent", "decimal", "hours"]
Direction = Literal["higher_is_better", "lower_is_better"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


def _check_expr(v: str, what: str) -> str:
    v = " ".join(str(v).split())
    if _UNSAFE.search(v):
        raise ValueError(f"{what}: comments and ';' are not allowed")
    return v


def _check_agg(v: str, what: str) -> str:
    v = _check_expr(v, what)
    if not _AGG.search(v):
        raise ValueError(f"{what} must aggregate with SUM(...) or COUNT(...): '{v}'")
    if _NON_ADDITIVE.search(v):
        raise ValueError(f"{what} must be additive (SUM / COUNT only, so periods and scope units can be combined): '{v}'")
    return v


class Dimension(Strict):
    label: str
    expr: str

    _e = field_validator("expr")(lambda cls, v: _check_expr(v, "dimension expr"))


class Source(Strict):
    label: str = ""
    from_: str = Field(alias="from")
    period: str = Field(default_factory=lambda: usecase().period.column)   # the numbered period column
    scope: str = Field(default_factory=lambda: usecase().scope.id)         # the scope-unit column (RLS key)
    dimensions: dict[str, Dimension] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _words(cls, v):
        """`period` / `scope` may also be written with the pack's own words (e.g. the unit's name)."""
        if isinstance(v, dict):
            uc = usecase()
            v = dict(v)
            for key, word in (("period", uc.period.name.split()[-1]), ("scope", uc.scope.unit)):
                if key not in v and word in v and word not in ("period", "scope"):
                    v[key] = v.pop(word)
        return v

    @field_validator("from_", "period", "scope")
    @classmethod
    def _safe(cls, v: str) -> str:
        return _check_expr(v, "source")

    @field_validator("dimensions", mode="before")
    @classmethod
    def _shorthand(cls, v):
        """`category: p.category` is short for `category: {label: Category, expr: p.category}`."""
        if isinstance(v, dict):
            return {k: ({"label": k.replace("_", " ").capitalize(), "expr": d} if isinstance(d, str) else d)
                    for k, d in v.items()}
        return v


class Value(Strict):
    """A governed measure: `sum`, or a ratio of sums `num / den * scale` (ratio of sums, never an average of ratios)."""
    sum: str | None = None
    num: str | None = None
    den: str | None = None
    scale: float = 1.0

    @model_validator(mode="after")
    def _shape(self) -> Value:
        if self.sum is not None:
            if self.num or self.den:
                raise ValueError("a value is either `sum` or `num`/`den`, not both")
            self.sum = _check_agg(self.sum, "sum")
        elif self.num and self.den:
            self.num, self.den = _check_agg(self.num, "num"), _check_agg(self.den, "den")
        else:
            raise ValueError("a value needs `sum`, or both `num` and `den`")
        return self

    @property
    def is_ratio(self) -> bool:
        return self.sum is None

    def measures(self) -> list[str]:
        return [self.sum] if self.sum is not None else [self.num, self.den]


class Plan(Value):
    source: str


class Material(Strict):
    """How big a change must be to count as a move: relative (`pct`, of the baseline) and/or absolute (`abs`, in the
    node's unit, e.g. percentage points). Either one being exceeded is enough."""
    pct: float | None = None
    abs: float | None = None


class Node(Strict):
    id: str
    label: str
    description: str = ""
    unit: Unit = "decimal"
    direction: Direction = "higher_is_better"
    source: str | None = None
    value: Value | None = None
    kpi: str | None = None
    plan: Plan | None = None
    decomposition: Literal["multiplicative", "additive", "mix_rate"] | None = None
    mix_dimension: str | None = None
    children: list[Node] = Field(default_factory=list)
    drivers: list[Node] = Field(default_factory=list)
    segments: list[str] = Field(default_factory=list)
    material: Material | None = None
    guidance: str = ""
    knowledge_refs: list[str] = Field(default_factory=list)   # knowledge documents (sections) that govern it
    # how this node relates to its parent
    exponent: Literal[1, -1] = 1                        # multiplicative parent: parent = ... × this^exponent
    sign: Literal[1, -1] = 1                            # additive parent: parent = ... + sign × this
    effect: Literal["positive", "negative"] = "positive"   # influence driver: parent moves with (+) / against (−) it
    component: Literal["mix", "rate"] | None = None     # child of a mix_rate parent: which effect this node is

    @model_validator(mode="before")
    @classmethod
    def _refs(cls, v):
        """Any `<name>_refs` list is read as knowledge_refs (definitions written before the generic name)."""
        if isinstance(v, dict) and "knowledge_refs" not in v:
            old = [k for k in v if isinstance(k, str) and k.endswith("_refs")]
            if len(old) == 1:
                v = {**v, "knowledge_refs": v[old[0]]}
                v.pop(old[0])
        return v

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not KEY.match(v):
            raise ValueError(f"node id '{v}' must be snake_case (a-z, 0-9, _)")
        return v

    @field_validator("guidance", "description", mode="before")
    @classmethod
    def _text(cls, v):
        return " ".join(str(v or "").split())

    def walk(self):
        yield self
        for c in [*self.children, *self.drivers]:
            yield from c.walk()


class Policy(Strict):
    min_share: float = Field(0.25, gt=0, le=1)      # follow a child that explains at least this share of the move
    max_branches: int = Field(2, ge=1, le=6)        # children / drivers followed per node
    max_depth: int = Field(5, ge=1, le=8)
    hotspot_share: float = Field(0.5, gt=0, le=1)   # one segment explaining this much of a node's move is a hotspot
    segment_top: int = Field(6, ge=3, le=20)        # segments listed per breakdown (the rest are grouped)
    default_material_pct: float = Field(2.0, ge=0)      # relative move that counts, when a node sets none
    default_material_abs_pct_points: float = Field(0.5, ge=0)   # for percent-unit nodes


class DriverTree(Strict):
    key: str
    name: str
    description: str = ""
    version: int = 1
    kpis: list[str] = Field(default_factory=list)
    personas: list[str] = Field(default_factory=list)      # initial grant when seeded; the registry owns it after
    questions: list[str] = Field(default_factory=list)
    baseline: Literal["previous", "rest", "peers"] = "previous"
    policy: Policy = Field(default_factory=Policy)
    sources: dict[str, Source]
    root: Node

    @field_validator("key")
    @classmethod
    def _key(cls, v: str) -> str:
        if not KEY.match(v):
            raise ValueError("key must be snake_case (a-z, 0-9, _), 2-60 characters")
        return v

    @field_validator("description", mode="before")
    @classmethod
    def _desc(cls, v):
        return " ".join(str(v or "").split())

    @model_validator(mode="after")
    def _consistent(self) -> DriverTree:
        errors: list[str] = []
        seen: set[str] = set()

        def check(n: Node, parent: Node | None, relation: str) -> None:
            where = f"node '{n.id}'"
            if n.id in seen:
                errors.append(f"{where}: duplicate id")
            seen.add(n.id)
            if n.component:
                if relation != "mix_rate":
                    errors.append(f"{where}: `component` is only for children of a mix_rate node")
                if n.value or n.children or n.segments:
                    errors.append(f"{where}: a mix/rate component has no value, children or segments of its own "
                                  "(its breakdown is by the parent's mix_dimension)")
            else:
                if not n.value or not n.source:
                    errors.append(f"{where}: needs `source` and `value`")
                elif n.source not in self.sources:
                    errors.append(f"{where}: unknown source '{n.source}'")
                else:
                    dims = self.sources[n.source].dimensions
                    errors.extend(f"{where}: segment '{d}' is not a dimension of source '{n.source}'"
                                  for d in n.segments if d not in dims)
            if n.plan and n.plan.source not in self.sources:
                errors.append(f"{where}: unknown plan source '{n.plan.source}'")
            if n.children and not n.decomposition:
                errors.append(f"{where}: has children but no `decomposition`")
            if n.decomposition and not n.children:
                errors.append(f"{where}: `decomposition` without children")
            if n.decomposition == "mix_rate":
                if not (n.value and n.value.is_ratio):
                    errors.append(f"{where}: mix_rate needs a ratio value (num / den)")
                if not n.mix_dimension or (n.source in self.sources
                                           and n.mix_dimension not in self.sources[n.source].dimensions):
                    errors.append(f"{where}: mix_rate needs `mix_dimension`, a dimension of its source")
                comps = sorted(c.component or "" for c in n.children)
                if comps != ["mix", "rate"]:
                    errors.append(f"{where}: mix_rate children must be one `component: mix` and one `component: rate`")
            for c in n.children:
                check(c, n, n.decomposition or "")
            for d in n.drivers:
                check(d, n, "influence")

        check(self.root, None, "root")
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def node(self, node_id: str) -> Node | None:
        return next((n for n in self.root.walk() if n.id == node_id), None)


def parse_tree(data: dict) -> DriverTree:
    return DriverTree.model_validate(data)


def tree_definition(tree: DriverTree) -> dict:
    """What is stored: only what the author wrote or changed (defaults are re-applied when it is parsed again)."""
    return tree.model_dump(by_alias=True, exclude_none=True, exclude_defaults=True) | {"key": tree.key, "name": tree.name}


def tree_yaml(definition: dict) -> str:
    """A stored definition as YAML in the schema's reading order (the database re-sorts JSON keys)."""
    import yaml
    try:
        data = tree_definition(parse_tree(definition))
        data = {"key": data.pop("key"), "name": data.pop("name"), **data}
    except ValueError:
        data = definition
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=110)


Node.model_rebuild()
