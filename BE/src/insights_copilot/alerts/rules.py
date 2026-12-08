"""An alert as a governed rule: what a person asked for, compiled and checked against the governed KPI catalog.

    "tell me when <KPI> at <unit> goes above 3"  ─► AlertSpec (chat tool arguments or the form)
                                                ─► compile_rule(): the KPI exists, the units are within the owner's
                                                   access, the condition is complete ─► an app.alert_rules row

A rule names a governed KPI (never SQL), a part of the owner's data scope (scope unit ids; none = all of it), a
condition (above / below a value, a GREEN / AMBER / RED status, a rise or fall vs the previous window), a window of
the latest complete periods, a cadence and the channels it is delivered on.

Words come from the use-case pack (what a scope unit and a period are called, the currency symbol), passed in as
`Terms`, so nothing here names a use case.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator

from insights_copilot.usecase import PeriodBinding

Condition = Literal["above", "below", "status", "rises", "falls"]
Cadence = Literal["daily", "weekly", "monthly"]
Channel = Literal["in_app", "email", "chat"]
STATUSES = ("RED", "AMBER", "GREEN")
CADENCE_WORDS = {"daily": "every day", "weekly": "every week", "monthly": "every month"}
CHANNEL_WORDS = {"in_app": "in the app", "email": "by email", "chat": "to your team chat channel"}


class RuleError(ValueError):
    """The request can't become a rule (shown to the user / the model as is)."""


@dataclass(frozen=True)
class Terms:
    """The pack's words: a scope unit, several, their group, a period, several, and the currency symbol."""
    unit: str = "item"
    units: str = "items"
    group: str = "group"
    period: str = "period"
    periods: str = "periods"
    currency: str = "$"


def pack_terms() -> Terms:
    """The pack's words for units and periods, as alerts write them."""
    from insights_copilot.usecase import usecase
    uc = usecase()
    return Terms(uc.scope.unit, uc.scope.units, uc.scope.group, uc.period.name, uc.period.names, uc.currency_symbol)


class AlertSpec(BaseModel):
    """What a person asks to be told about: the arguments of the chat tool `set_alert` and of the alert form."""
    kpi_code: str = Field(description="The governed KPI to watch (a code from the list).", max_length=12)
    condition: Condition = Field(description="above / below a value; status = the KPI's RED/AMBER/GREEN status; "
                                             "rises / falls = a change vs the previous window.")
    threshold: float | None = Field(None, description="above/below: the value in the KPI's unit (3 for 3%). "
                                                      "rises/falls: the size of the change (see change_basis).")
    change_basis: Literal["percent", "absolute"] = Field(
        "percent", description="rises/falls: percent = relative change in %, absolute = change in the KPI's unit.")
    statuses: list[Literal["RED", "AMBER", "GREEN"]] = Field(
        default_factory=list, description="status: the statuses that should fire, e.g. ['RED'] or ['AMBER', 'RED'].")
    scope_ids: list[str] = Field(default_factory=list, description="Ids of the units to watch; empty = all of them.")
    combine: Literal["each", "overall"] = Field(
        "each", description="each = check every unit on its own (fires for any that meets it); overall = the KPI "
                            "rolled up across the units.")
    window_periods: int = Field(1, ge=1, le=26, description="How many of the latest complete periods to look at "
                                                             "together (1 = the latest one).")
    cadence: Cadence = Field("weekly", description="How often to check: daily, weekly or monthly.")
    channels: list[Channel] = Field(default_factory=list, description=(
        "Leave EMPTY to use the person's own defaults. Only when the user explicitly names a channel: 'email', or "
        "'chat' = their team chat channel (Slack / Teams / Google Chat), not this conversation."))
    name: str = Field("", max_length=160, description="A short name for the alert, in the user's words.")

    @field_validator("kpi_code", mode="before")
    @classmethod
    def _code(cls, v):
        return str(v or "").strip().upper()

    @field_validator("statuses", mode="before")
    @classmethod
    def _statuses(cls, v):
        return [str(s).strip().upper() for s in v or []]

    @field_validator("scope_ids", mode="before")
    @classmethod
    def _ids(cls, v):
        return [str(s).strip() for s in v or [] if str(s).strip()]


class AlertEdit(BaseModel):
    """The chat tool `edit_alert`: change one of the user's alerts. Every field left out (null) stays as it is."""
    alert_id: str = Field(description="The alert's id from the list of the user's alerts (the 8 characters in [...]).")
    kpi_code: str | None = Field(None, max_length=12, description="A different KPI to watch.")
    condition: Condition | None = Field(None, description="A different condition.")
    threshold: float | None = Field(None, description="A new value (above/below) or size of change (rises/falls).")
    change_basis: Literal["percent", "absolute"] | None = None
    statuses: list[Literal["RED", "AMBER", "GREEN"]] | None = None
    scope_ids: list[str] | None = Field(None, description="The units to watch from now on ([] = all of them).")
    combine: Literal["each", "overall"] | None = None
    window_periods: int | None = Field(None, ge=1, le=26)
    cadence: Cadence | None = None
    add_channels: list[Literal["email", "chat"]] | None = Field(None, description=(
        "Channels to add: 'email', or 'chat' = the user's team chat channel (Slack / Teams / Google Chat), not this "
        "conversation. The channels it already uses stay."))
    remove_channels: list[Literal["email", "chat"]] | None = Field(None, description="Channels to stop delivering to.")
    name: str | None = Field(None, max_length=160)

    def patch(self, current_channels: list[str]) -> dict:
        """The fields to change on the rule (channels: the current ones plus / minus the ones named)."""
        out = {k: v for k, v in self.model_dump(exclude={"alert_id", "add_channels", "remove_channels"}).items()
               if v is not None}
        if self.add_channels or self.remove_channels:
            keep = [c for c in current_channels if c not in (self.remove_channels or [])]
            out["channels"] = list(dict.fromkeys([*keep, *(self.add_channels or [])]))
        return out

    @field_validator("statuses", mode="before")
    @classmethod
    def _statuses(cls, v):
        return None if v is None else [str(s).strip().upper() for s in v]


RULE_FIELDS = ("kpi_id", "condition", "threshold", "change_basis", "statuses", "scope_ids", "combine",
               "window_periods", "cadence", "channels", "name")
# Changing one of these makes the rule say something else: a new version, which may fire again for the same window
SEMANTIC_FIELDS = ("kpi_id", "condition", "threshold", "change_basis", "statuses", "scope_ids", "combine",
                   "window_periods")


def compile_rule(spec: AlertSpec, kpi: dict | None, allowed_ids: list[str], terms: Terms,
                 default_channels: list[str] | None = None, names: dict[str, str] | None = None) -> dict:
    """The rule fields for app.alert_rules, or RuleError saying what is missing or not allowed.
    `kpi` is the app.kpi_definitions row (kpi_id, kpi_code, kpi_name, unit, direction) or None when unknown;
    `allowed_ids` the owner's scope unit ids now."""
    if not kpi:
        raise RuleError(f"There is no KPI '{spec.kpi_code}' to watch. Use one of the KPI codes listed.")
    cond = spec.condition
    if cond in ("above", "below", "rises", "falls") and spec.threshold is None:
        raise RuleError(f"An alert on '{cond}' needs a threshold: the value (or change) that should trigger it.")
    if cond in ("rises", "falls") and spec.threshold is not None and spec.threshold <= 0:
        raise RuleError("The change that triggers a rises/falls alert must be more than 0.")
    statuses = sorted(set(spec.statuses), key=STATUSES.index)
    if cond == "status" and not statuses:
        raise RuleError("A status alert needs the statuses that should trigger it, e.g. RED.")
    by_key = {i.lower(): i for i in allowed_ids}           # ids as the data has them, whatever case they were written in
    ids = list(dict.fromkeys(by_key.get(i.lower(), i) for i in spec.scope_ids))
    if outside := [i for i in ids if i not in allowed_ids]:
        raise RuleError(f"{', '.join(outside)} {'is' if len(outside) == 1 else 'are'} not among your {terms.units} "
                        f"({', '.join(allowed_ids) or 'none'}). An alert can only watch data you can see.")
    if not allowed_ids:
        raise RuleError(f"You have no {terms.units} in your data access, so there is nothing to watch.")
    if set(ids) == set(allowed_ids):
        ids = []                                  # all of them: follows the owner's access as it changes
    channels = list(dict.fromkeys(["in_app", *(spec.channels or default_channels or [])]))
    rule = {"kpi_id": kpi["kpi_id"], "condition": cond,
            "threshold": None if cond == "status" else float(spec.threshold),
            "change_basis": spec.change_basis if cond in ("rises", "falls") else "percent",
            "statuses": statuses if cond == "status" else [], "scope_ids": ids,
            "combine": spec.combine if (len(ids) != 1 or not ids) else "each",
            "window_periods": spec.window_periods, "cadence": spec.cadence, "channels": channels}
    rule["name"] = (spec.name or "").strip()[:160] or condition_text(rule, kpi, terms, names, with_kpi=True)[:160]
    return rule


# -- words --------------------------------------------------------------------------------------------------------
def fmt_value(unit: str, v: float | None, terms: Terms = Terms()) -> str:
    """A KPI value as people read it, by the KPI's unit (percent, a currency amount, a count, a ratio, bps)."""
    if v is None:
        return "n/a"
    v = float(v)
    if unit == "percent":
        return f"{v:,.1f}%"
    if unit == "usd":
        return f"{'-' if v < 0 else ''}{terms.currency}{abs(v):,.2f}"
    if unit == "count":
        return f"{v:,.0f}"
    if unit == "bps":
        return f"{v:,.0f} bps"
    return f"{v:,.2f}"


def fmt_change(rule: dict, unit: str, terms: Terms = Terms()) -> str:
    """The size of a rises/falls change: '10%' (relative), or in the KPI's unit ('1.5 pts' for a percent KPI)."""
    t = float(rule.get("threshold") or 0)
    if rule.get("change_basis") != "absolute":
        return f"{t:g}%"
    return f"{t:g} pts" if unit == "percent" else fmt_value(unit, t, terms)


def scope_text(rule: dict, terms: Terms, names: dict[str, str] | None = None) -> str:
    """Which units a rule watches, in words ("all your <units>", "<id> <name>")."""
    ids = list(rule.get("scope_ids") or [])
    names = names or {}
    label = lambda i: f"{i} {names[i]}" if names.get(i) and names[i] != i else i
    if not ids:
        return f"across all your {terms.units}" if rule.get("combine") == "overall" else f"at any of your {terms.units}"
    if len(ids) == 1:
        return f"at {label(ids[0])}"
    listed = ", ".join(label(i) for i in ids)
    return f"across {listed} combined" if rule.get("combine") == "overall" else f"at any of {listed}"


def window_text(rule: dict, terms: Terms) -> str:
    """The rule's window in words ("the latest <period>", "the latest 4 <periods>")."""
    n = int(rule.get("window_periods") or 1)
    return f"the latest {terms.period}" if n == 1 else f"the latest {n} {terms.periods}"


def condition_text(rule: dict, kpi: dict, terms: Terms, names: dict[str, str] | None = None,
                   with_kpi: bool = True, verb: bool = False) -> str:
    """'<KPI> above 3.0% at any of your units', '<KPI> is RED at <unit>', '<KPI> falls 10% vs the previous period'."""
    name = kpi.get("kpi_name") or kpi.get("kpi_code") or "KPI"
    unit = kpi.get("unit") or ""
    c = rule["condition"]
    if c in ("above", "below"):
        what = f"{'is ' if verb else ''}{c} {fmt_value(unit, rule['threshold'], terms)}"
    elif c == "status":
        what = "is " + " or ".join(rule.get("statuses") or [])
    else:
        n = int(rule.get("window_periods") or 1)
        prev = f"the previous {terms.period}" if n == 1 else f"the previous {n} {terms.periods}"
        what = f"{c} by {fmt_change(rule, unit, terms)} or more vs {prev}"
    return f"{name + ' ' if with_kpi else ''}{what} {scope_text(rule, terms, names)}"


def describe(rule: dict, kpi: dict, terms: Terms, names: dict[str, str] | None = None) -> str:
    """The whole rule in one sentence, as the alert card and the admin screen show it."""
    ch = [CHANNEL_WORDS[c] for c in rule.get("channels") or ["in_app"] if c in CHANNEL_WORDS]
    return (f"When {condition_text(rule, kpi, terms, names, verb=True)} in {window_text(rule, terms)}; checked "
            f"{CADENCE_WORDS.get(rule.get('cadence', 'weekly'), rule.get('cadence'))}, delivered {', '.join(ch)}.")


# -- periods ------------------------------------------------------------------------------------------------------
def latest_period(p: PeriodBinding, today: date) -> int:
    """The latest complete period by the calendar, within the periods that have data."""
    done = (today - p.calendar_start).days // p.days            # periods whose last day is before today
    return max(p.first, min(p.last, done))


def windows(p: PeriodBinding, n: int, latest: int) -> tuple[tuple[int, int], tuple[int, int] | None]:
    """(the window the rule looks at, the window before it of the same length or None when there is no data for it)."""
    hi = latest
    lo = max(p.first, hi - n + 1)
    plo, phi = lo - (hi - lo + 1), lo - 1
    return (lo, hi), ((plo, phi) if plo >= p.first else None)


def period_key(lo: int, hi: int) -> str:
    """A window of periods as a key ("27-30")."""
    return str(hi) if lo == hi else f"{lo}-{hi}"


def period_text(lo: int, hi: int, terms: Terms) -> str:
    """A window of periods in the pack's words."""
    return f"{terms.period} {hi}" if lo == hi else f"{terms.periods} {lo}-{hi}"


# -- schedule -----------------------------------------------------------------------------------------------------
def zone(tz: str | None) -> ZoneInfo:
    """A time zone by name, UTC when unknown."""
    try:
        return ZoneInfo(tz or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def next_run(cadence: str, tz: str | None, now: datetime, hour: int = 7, weekday: int = 0) -> datetime:
    """The next scheduled check after `now` (UTC): at `hour` local time every day, on `weekday` every week, or on the
    1st of every month, in the owner's timezone."""
    z = zone(tz)
    local = now.astimezone(z)
    at = lambda d: datetime.combine(d, time(hour % 24), tzinfo=z)
    d = local.date()
    if cadence == "daily":
        cand = at(d)
        if cand <= local:
            cand = at(d + timedelta(days=1))
    elif cadence == "weekly":
        ahead = (weekday - d.weekday()) % 7
        cand = at(d + timedelta(days=ahead))
        if cand <= local:
            cand = at(d + timedelta(days=ahead + 7))
    else:
        cand = at(d.replace(day=1))
        if cand <= local:
            first = (d.replace(day=1) + timedelta(days=32)).replace(day=1)
            cand = at(first)
    return cand.astimezone(UTC)


def quiet_until(now: datetime, tz: str | None, start: int | None, end: int | None) -> datetime | None:
    """When quiet hours (local [start, end), may wrap midnight) are on now: the time they end (UTC); else None."""
    if start is None or end is None or start == end:
        return None
    z = zone(tz)
    local = now.astimezone(z)
    h = local.hour
    inside = start <= h < end if start < end else (h >= start or h < end)
    if not inside:
        return None
    day = local.date() if h < end else local.date() + timedelta(days=1)
    return datetime.combine(day, time(end), tzinfo=z).astimezone(UTC)
