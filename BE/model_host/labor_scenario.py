"""Labor hours what-if: what happens to cost, productivity and sales if scheduled hours change.

    daily store data ─► log(conversion) = store + weekday effects + beta * log(labor hours per 100 visitors)
                        (OLS; beta = how conversion responds to staffing coverage, with its standard error)
    scenario         ─► hours x (1 + change) on the chosen days; conversion x (1 + change)^beta; traffic and
                        basket value held; cost at each store's average hourly cost
                     ─► baseline vs scenario per average week, 80% interval from beta's uncertainty

Honest by construction: when the history shows no measurable link between staffing and conversion, the model
says so (sales hold in the central estimate) and warns when a scenario takes coverage outside the observed range.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from model_host.common import (SCENARIO_COLUMNS, SCENARIO_OUTPUTS, Z80, InputError, MetricRow, Prediction,
                               check_stores, check_weeks, fixed_effects, ols, scope_label)
from model_host.data import Dataset

KEY = "labor-scenario"
VERSION = "1.0.0"
WEEKEND = {"Saturday", "Sunday"}
DEFAULT_BASELINE_WEEKS = 4


class LaborScenario:
    def __init__(self, ds: Dataset):
        self.ds = ds
        d = ds.daily.copy()
        d["coverage"] = d.actual_labor_hours / d.foot_traffic * 100          # labor hours per 100 visitors
        d["conv"] = d.transaction_count / d.foot_traffic
        self.daily = d
        X = fixed_effects(d, ["store_id", "day_of_week"])
        X["log_coverage"] = np.log(d.coverage)
        self.fit = ols(np.log(d.conv.to_numpy()), X)
        self.beta, self.beta_se = self.fit.get("log_coverage")
        self.coverage_range = d.groupby("store_id").coverage.quantile([0.05, 0.95]).unstack()

    @property
    def significant(self) -> bool:
        return abs(self.beta) > 2 * self.beta_se

    def descriptor(self) -> dict:
        ds = self.ds
        return {
            "key": KEY, "name": "Labor hours what-if", "kind": "simulation", "version": VERSION,
            "description": "Estimates what a change in labor hours does to labor cost, sales per labor hour, labor "
                           "cost % of sales, conversion and net sales, per average week, compared with a baseline of "
                           "recent actual weeks. The effect on conversion is learned from how conversion moved with "
                           "staffing coverage (labor hours per visitor) in the history.",
            "inputs": {
                "type": "object", "additionalProperties": False, "required": ["labor_change_pct"],
                "properties": {
                    "store_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                                  "description": "Stores in the scenario (default: all the caller may see)."},
                    "labor_change_pct": {"type": "number", "minimum": -50, "maximum": 50,
                                         "description": "Change in labor hours, in percent: -10 = cut hours by 10%."},
                    "days": {"type": "string", "enum": ["all", "weekdays", "weekends"], "default": "all",
                             "description": "Which days the change applies to (weekends = Saturday and Sunday)."},
                    "first_week": {"type": "integer", "minimum": ds.first_week, "maximum": ds.last_week,
                                   "description": "First fiscal week of the baseline (default: the last "
                                                  f"{DEFAULT_BASELINE_WEEKS} weeks of data)."},
                    "last_week": {"type": "integer", "minimum": ds.first_week, "maximum": ds.last_week,
                                  "description": "Last fiscal week of the baseline (default: the latest week)."},
                    "breakdown": {"type": "string", "enum": ["total", "by_store"], "default": "total",
                                  "description": "Selected stores combined, or one block of metrics per store."},
                },
            },
            "scope_input": "store_ids",
            "outputs": {"columns": SCENARIO_OUTPUTS},
            "examples": ["What if we cut weekday labor hours by 10%?",
                         "What happens to labor cost % if I add 5% hours on weekends?",
                         "How much would a 15% cut in hours save, and what would it do to sales?"],
            "training": {"data": "daily store traffic, transactions and labor hours (fact_store_daily)",
                         "period": ds.period(), "stores": list(ds.stores),
                         "metrics": {"elasticity": round(self.beta, 3), "elasticity_se": round(self.beta_se, 3),
                                     "significant": self.significant, "r2": round(self.fit.r2, 3),
                                     "observations": self.fit.n}},
            "limitations": [
                "Learned from observed day-to-day variation in staffing; large cuts beyond that range may hurt "
                "service and conversion more than the model can see.",
                "Traffic and average transaction value are held constant.",
                "Labor cost scales with hours at each store's average hourly cost (no overtime or minimum-shift rules)."],
        }

    def predict(self, inputs: dict) -> Prediction:
        ds = self.ds
        stores = check_stores(inputs.get("store_ids"), ds.stores)
        if inputs.get("labor_change_pct") is None:
            raise InputError("labor_change_pct is required (e.g. -10 for a 10% cut).")
        pct = float(inputs["labor_change_pct"])
        if not -50 <= pct <= 50:
            raise InputError("labor_change_pct must be between -50 and 50.")
        days = inputs.get("days") or "all"
        first, last = check_weeks(inputs.get("first_week"), inputs.get("last_week"), ds.first_week, ds.last_week,
                                  max(ds.first_week, ds.last_week - DEFAULT_BASELINE_WEEKS + 1))
        n_weeks = last - first + 1
        f = 1 + pct / 100
        d = self.daily[self.daily.store_id.isin(stores) & self.daily.fiscal_week.between(first, last)].copy()
        d["affected"] = (True if days == "all" else d.day_of_week.isin(WEEKEND) if days == "weekends"
                         else ~d.day_of_week.isin(WEEKEND))

        def metrics(g: pd.DataFrame, beta: float) -> dict:
            a = g[g.affected]
            conv_factor = f ** beta
            hours = g.actual_labor_hours.sum() + a.actual_labor_hours.sum() * (f - 1)
            cost = g.labor_cost.sum() + a.labor_cost.sum() * (f - 1)
            atv = g.net_sales / g.transaction_count
            tx_delta = (a.transaction_count * (conv_factor - 1)).sum()
            sales_delta = (a.transaction_count * (conv_factor - 1) * atv[g.affected]).sum()
            return {"hours": hours, "cost": cost, "tx": g.transaction_count.sum() + tx_delta,
                    "sales": g.net_sales.sum() + sales_delta, "traffic": g.foot_traffic.sum()}

        lo_b, hi_b = self.beta - Z80 * self.beta_se, self.beta + Z80 * self.beta_se
        groups = [(scope_label(stores), d)]
        if (inputs.get("breakdown") or "total") == "by_store" and len(stores) > 1:
            groups = [(s, d[d.store_id == s]) for s in stores] + groups
        rows: list[dict] = []
        for scope, g in groups:
            base = metrics(g.assign(affected=False), 0.0)
            mid, lo, hi = metrics(g, self.beta), metrics(g, lo_b), metrics(g, hi_b)
            w = lambda m, k: m[k] / n_weeks  # noqa: E731  per average week
            ratio = lambda m, k, by: m[k] / m[by]  # noqa: E731
            spread = lambda fn: (min(fn(lo), fn(hi)), max(fn(lo), fn(hi)))  # noqa: E731
            sales_lo, sales_hi = spread(lambda m: w(m, "sales"))
            conv_lo, conv_hi = spread(lambda m: ratio(m, "tx", "traffic") * 100)
            splh_lo, splh_hi = spread(lambda m: ratio(m, "sales", "hours"))
            lcp_lo, lcp_hi = spread(lambda m: ratio(m, "cost", "sales") * 100)
            tx_lo, tx_hi = spread(lambda m: w(m, "tx"))
            rows += [r.as_row(scope) for r in [
                MetricRow("Labor hours per week", "hours", w(base, "hours"), w(mid, "hours"), digits=1),
                MetricRow("Labor cost per week", "usd", w(base, "cost"), w(mid, "cost")),
                MetricRow("Conversion rate", "percent", ratio(base, "tx", "traffic") * 100,
                          ratio(mid, "tx", "traffic") * 100, conv_lo, conv_hi, digits=2),
                MetricRow("Transactions per week", "count", w(base, "tx"), w(mid, "tx"), tx_lo, tx_hi),
                MetricRow("Net sales per week", "usd", w(base, "sales"), w(mid, "sales"), sales_lo, sales_hi),
                MetricRow("Sales per labor hour", "usd", ratio(base, "sales", "hours"), ratio(mid, "sales", "hours"),
                          splh_lo, splh_hi, digits=2),
                MetricRow("Labor cost % of sales", "percent", ratio(base, "cost", "sales") * 100,
                          ratio(mid, "cost", "sales") * 100, lcp_lo, lcp_hi, digits=2)]]

        total = [r for r in rows if r["scope"] == scope_label(stores)]
        pick = {r["metric"]: r for r in total}
        warnings = []
        a = d[d.affected]
        rng = self.coverage_range.loc[a.store_id]
        outside = ((a.coverage.to_numpy() * f < rng[0.05].to_numpy()) |
                   (a.coverage.to_numpy() * f > rng[0.95].to_numpy())).mean() if len(a) else 0
        if outside > 0.25:
            warnings.append(f"On {outside:.0%} of the affected days the scenario's staffing (labor hours per "
                            "visitor) is outside the range seen in the history: the effect on service and "
                            "conversion may be larger than estimated.")
        assumptions = [f"Baseline: actual fiscal weeks {first}-{last}, shown per average week.",
                       f"Change applied to {'all days' if days == 'all' else days} ({pct:+g}% hours); traffic and "
                       "average transaction value held constant; labor cost at each store's average hourly cost."]
        assumptions.append(
            f"Conversion responds to staffing with elasticity {self.beta:.3f} (±{self.beta_se:.3f}); "
            + ("a measurable effect in the history." if self.significant else
               "the history shows no measurable link between staffing and conversion, so the central estimate "
               "keeps sales almost unchanged."))
        summary = {"labor_change_pct": pct, "days": days, "baseline_weeks": f"{first}-{last}",
                   "labor_cost_change_per_week": pick["Labor cost per week"]["change"],
                   "net_sales_change_per_week": pick["Net sales per week"]["change"],
                   "net_sales_change_low": round(pick["Net sales per week"]["scenario_low"] -
                                                 pick["Net sales per week"]["baseline"], 0),
                   "net_sales_change_high": round(pick["Net sales per week"]["scenario_high"] -
                                                  pick["Net sales per week"]["baseline"], 0),
                   "labor_cost_pct_baseline": pick["Labor cost % of sales"]["baseline"],
                   "labor_cost_pct_scenario": pick["Labor cost % of sales"]["scenario"],
                   "elasticity": round(self.beta, 3)}
        when = "" if days == "all" else f" on {days}"
        return Prediction(title=f"Labor hours {pct:+g}%{when}: impact per week ({', '.join(stores)})",
                          columns=SCENARIO_COLUMNS, rows=rows, summary=summary, assumptions=assumptions,
                          warnings=warnings)
