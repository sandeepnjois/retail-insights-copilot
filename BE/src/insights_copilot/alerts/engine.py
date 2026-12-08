"""Checking a rule: the governed KPI's results for the window (and the window before, for rises / falls) in, the units
that meet the rule out. Pure functions over `run_kpi` results, so they are tested without services.

    run_kpi(window)   ─► {by_scope: [{<scope id>: .., value, status}], rollup: {value, status}}
    run_kpi(previous) ─┘   (rises / falls only)
                       ─► evaluate() ─► [Breach]  (each unit on its own, or the rollup when combine = overall)
                       ─► summary() ─► the notification's title and message
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from insights_copilot.alerts.rules import Terms, condition_text, fmt_value, period_text

OVERALL = "*"                # breach_key / scope_id of a rule checked on the rollup


@dataclass
class Breach:
    """One unit (or the overall rollup) that meets the rule in a check: its value, status, previous value and change."""
    scope_id: str            # a unit id, or OVERALL
    name: str
    value: float | None
    status: str | None
    previous: float | None = None
    change: float | None = None

    def to_dict(self) -> dict:
        """The breach as stored in the event and shown on the card."""
        return asdict(self)


@dataclass
class Check:
    """What one check saw: every unit's value (for the card and the admin screen) and the breaches."""
    values: list[dict]
    breaches: list[Breach]
    no_data: bool = False


def _num(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def by_unit(result: dict | None, scope_column: str, evaluate_on: str = "value") -> dict[str, dict]:
    """run_kpi's per-unit rows as {unit id: {value, status}}."""
    out = {}
    for r in (result or {}).get("by_scope") or []:
        sid = r.get(scope_column)
        if sid is not None:
            out[str(sid)] = {"value": _num(r.get(evaluate_on, r.get("value"))), "status": r.get("status")}
    return out


def change_of(cur: float | None, prev: float | None, basis: str) -> float | None:
    """The change from prev to cur: in percent of prev (relative) or in the KPI's unit (absolute)."""
    if cur is None or prev is None:
        return None
    if basis == "absolute":
        return cur - prev
    if prev == 0:
        return None
    return (cur - prev) / abs(prev) * 100


def meets(rule: dict, value: float | None, status: str | None, change: float | None) -> bool:
    """Whether a value / status / change meets the rule's condition (above, below, status, rises, falls)."""
    c, t = rule["condition"], _num(rule.get("threshold"))
    if c == "status":
        return status is not None and status in (rule.get("statuses") or [])
    if c == "above":
        return value is not None and t is not None and value > t
    if c == "below":
        return value is not None and t is not None and value < t
    if c == "rises":
        return change is not None and t is not None and change >= t
    if c == "falls":
        return change is not None and t is not None and -change >= t
    return False


def evaluate(rule: dict, current: dict | None, previous: dict | None, units: list[str], names: dict[str, str],
             scope_column: str, evaluate_on: str = "value") -> Check:
    """Which of `units` (the rule's units within the owner's access) meet the rule, from run_kpi results."""
    basis = rule.get("change_basis") or "percent"
    if rule.get("combine") == "overall" and len(units) > 1:
        roll, proll = (current or {}).get("rollup") or {}, (previous or {}).get("rollup") or {}
        # the same field as each unit's value and the rollup's status (e.g. a variance, not the raw value)
        v, pv = _num(roll.get(evaluate_on, roll.get("value"))), _num(proll.get(evaluate_on, proll.get("value")))
        ch = change_of(v, pv, basis)
        values = [{"scope_id": OVERALL, "name": "overall", "value": v, "status": roll.get("status"),
                   "previous": pv, "change": ch}]
        breaches = [Breach(OVERALL, "overall", v, roll.get("status"), pv, ch)] if meets(rule, v, roll.get("status"), ch) else []
        return Check(values, breaches, no_data=v is None)
    cur, prev = by_unit(current, scope_column, evaluate_on), by_unit(previous, scope_column, evaluate_on)
    values, breaches = [], []
    for u in units:
        row = cur.get(u)
        if not row:
            continue
        pv = (prev.get(u) or {}).get("value")
        ch = change_of(row["value"], pv, basis)
        values.append({"scope_id": u, "name": names.get(u) or u, "value": row["value"], "status": row["status"],
                       "previous": pv, "change": ch})
        if meets(rule, row["value"], row["status"], ch):
            breaches.append(Breach(u, names.get(u) or u, row["value"], row["status"], pv, ch))
    return Check(values, breaches, no_data=not values)


def breach_key(breaches: list[Breach]) -> str:
    """The set of breaching units as a stable key, so the same breach in the same window fires once."""
    return ",".join(sorted(b.scope_id for b in breaches))


def severity(rule: dict, b: Breach, direction: str) -> float:
    """How far a breach is past the rule (to pick the worst one to explain first)."""
    if rule["condition"] == "status":
        return {"RED": 2.0, "AMBER": 1.0}.get(b.status or "", 0.0)
    if rule["condition"] in ("rises", "falls"):
        return abs(b.change or 0)
    t = float(rule.get("threshold") or 0)
    return abs((b.value or 0) - t)


def _unit_label(b: Breach) -> str:
    return b.scope_id if b.name in ("", b.scope_id) else f"{b.scope_id} {b.name}"


def breach_text(rule: dict, kpi: dict, b: Breach, terms: Terms) -> str:
    """One breach in words for the notification, in the KPI's unit and the pack's words."""
    unit = kpi.get("unit") or ""
    v = fmt_value(unit, b.value, terms)
    where = "overall" if b.scope_id == OVERALL else _unit_label(b)
    if rule["condition"] in ("rises", "falls") and b.previous is not None:
        delta = (f"{b.change:+.1f}%" if (rule.get("change_basis") or "percent") == "percent"
                 else fmt_value(unit, b.change, terms))
        return f"{where}: {v} (was {fmt_value(unit, b.previous, terms)}, {delta})"
    return f"{where}: {v}" + (f" ({b.status})" if b.status and rule["condition"] == "status" else "")


def summary(rule: dict, kpi: dict, check: Check, lo: int, hi: int, terms: Terms,
            names: dict[str, str] | None = None) -> tuple[str, str, list[str]]:
    """(title, one-line message, one line per breach) for the notification."""
    period = period_text(lo, hi, terms)
    kname = kpi.get("kpi_name") or kpi.get("kpi_code")
    lines = [breach_text(rule, kpi, b, terms) for b in check.breaches]
    rule_words = condition_text(rule, kpi, terms, names, with_kpi=False)
    if len(check.breaches) == 1:
        b = check.breaches[0]
        where = "overall" if b.scope_id == OVERALL else f"at {_unit_label(b)}"
        if rule["condition"] in ("rises", "falls"):
            msg = f"{kname} {'rose' if rule['condition'] == 'rises' else 'fell'} {where} in {period}: {lines[0].split(': ', 1)[1]}."
        elif rule["condition"] == "status":
            msg = f"{kname} is {b.status} {where} in {period} ({fmt_value(kpi.get('unit') or '', b.value, terms)})."
        else:
            msg = f"{kname} was {fmt_value(kpi.get('unit') or '', b.value, terms)} {where} in {period}, " \
                  f"{rule['condition']} {fmt_value(kpi.get('unit') or '', rule['threshold'], terms)}."
    else:
        msg = f"{kname} met your alert at {len(check.breaches)} {terms.units} in {period} ({rule_words})."
    return rule.get("name") or kname, msg, lines
