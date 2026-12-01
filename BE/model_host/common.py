"""Shared pieces of the reference models: OLS with standard errors, scenario tables, input checks."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

Z80 = 1.2816              # two-sided 80% interval (the contract's default interval)


class InputError(ValueError):
    """Inputs the model can't use (reported as HTTP 422 with the message)."""


@dataclass
class Ols:
    coef: np.ndarray
    se: np.ndarray
    names: list[str]
    r2: float
    n: int

    def get(self, name: str) -> tuple[float, float]:
        i = self.names.index(name)
        return float(self.coef[i]), float(self.se[i])


def ols(y: np.ndarray, X: pd.DataFrame) -> Ols:
    """Ordinary least squares with classical standard errors."""
    A = X.to_numpy(dtype=float)
    coef, *_ = np.linalg.lstsq(A, y, rcond=None)
    resid = y - A @ coef
    dof = max(1, len(y) - A.shape[1])
    sigma2 = float(resid @ resid) / dof
    cov = sigma2 * np.linalg.pinv(A.T @ A)
    r2 = 1 - float(resid @ resid) / float(((y - y.mean()) ** 2).sum())
    return Ols(coef, np.sqrt(np.diag(cov)), list(X.columns), r2, len(y))


def fixed_effects(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Dummy columns for categorical effects (first level of each dropped; an intercept is added)."""
    X = pd.get_dummies(df[cols].astype(str), drop_first=True, dtype=float)
    X.insert(0, "intercept", 1.0)
    return X


def check_stores(requested: list[str] | None, known: tuple[str, ...]) -> list[str]:
    stores = list(dict.fromkeys(requested or known))
    if bad := [s for s in stores if s not in known]:
        raise InputError(f"Unknown store id(s): {', '.join(bad)}. Known: {', '.join(known)}.")
    return stores


def check_weeks(first: int | None, last: int | None, lo: int, hi: int, default_first: int) -> tuple[int, int]:
    first = lo if first is None and last is not None else default_first if first is None else first
    last = hi if last is None else last
    if not (lo <= first <= last <= hi):
        raise InputError(f"Baseline weeks must be within fiscal weeks {lo}-{hi} (first <= last); got {first}-{last}.")
    return first, last


def scope_label(stores: list[str]) -> str:
    return stores[0] if len(stores) == 1 else f"All selected ({', '.join(stores)})"


@dataclass
class MetricRow:
    metric: str
    unit: str
    baseline: float
    scenario: float
    low: float | None = None
    high: float | None = None
    digits: int = 0

    def as_row(self, scope: str) -> dict:
        base, scen = float(self.baseline), float(self.scenario)
        change = scen - base
        lo, hi = (sorted((float(self.low), float(self.high))) if self.low is not None and self.high is not None
                  else (None, None))
        r = lambda v: None if v is None else round(float(v), self.digits) + 0.0  # noqa: E731  (+0.0: no "-0.0")
        return {"scope": scope, "metric": self.metric, "unit": self.unit, "baseline": r(base),
                "scenario": r(scen), "change": r(change),
                "change_pct": round(change / base * 100, 1) + 0.0 if base else None,
                "scenario_low": r(lo), "scenario_high": r(hi)}


SCENARIO_COLUMNS = ["scope", "metric", "unit", "baseline", "scenario", "change", "change_pct",
                    "scenario_low", "scenario_high"]
SCENARIO_OUTPUTS = [
    {"name": "scope", "type": "string", "description": "Store id, or all selected stores combined"},
    {"name": "metric", "type": "string", "description": "What is measured (per average week of the baseline)"},
    {"name": "unit", "type": "string", "description": "usd, hours, percent or count"},
    {"name": "baseline", "type": "number", "description": "Actual value in the baseline weeks"},
    {"name": "scenario", "type": "number", "description": "Model estimate under the scenario (central)"},
    {"name": "change", "type": "number", "description": "scenario - baseline"},
    {"name": "change_pct", "type": "number", "description": "change as % of baseline"},
    {"name": "scenario_low", "type": "number", "description": "Lower end of the 80% interval for the scenario value"},
    {"name": "scenario_high", "type": "number", "description": "Upper end of the 80% interval for the scenario value"},
]


@dataclass
class Prediction:
    title: str
    columns: list[str]
    rows: list[dict]
    summary: dict = field(default_factory=dict)
    assumptions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    interval: float | None = 0.8
