"""In-stock what-if: what conversion and sales do if the out-of-stock rate changes.

    weekly store panel ─► conversion (pp) = store effect + beta * out-of-stock rate (pp)   (OLS, store fixed effects)
    scenario           ─► a target OOS rate (overall, or for one category) or a change in points; the overall rate
                          moves by the category's share of SKU-weeks; conversion moves by beta per point
                       ─► transactions = traffic x conversion; net sales at the baseline basket value

The out-of-stock rate follows the governed KPI definition: days out of stock / (SKU-weeks x 7).
"""

from __future__ import annotations

from model_host.common import (
    SCENARIO_COLUMNS,
    SCENARIO_OUTPUTS,
    Z80,
    InputError,
    MetricRow,
    Prediction,
    check_stores,
    check_weeks,
    fixed_effects,
    ols,
    scope_label,
)
from model_host.data import Dataset

KEY = "instock-scenario"
VERSION = "1.0.0"


class InstockScenario:
    def __init__(self, ds: Dataset):
        self.ds = ds
        inv = ds.inventory
        self.oos_cat = (inv.groupby(["store_id", "fiscal_week", "category"], as_index=False)
                        .agg(oos_days=("days_out_of_stock", "sum"), sku_weeks=("sku", "count")))
        oos = (self.oos_cat.groupby(["store_id", "fiscal_week"], as_index=False)[["oos_days", "sku_weeks"]].sum())
        oos["oos_rate"] = oos.oos_days / (oos.sku_weeks * 7) * 100
        wk = (ds.daily.groupby(["store_id", "fiscal_week"], as_index=False)
              [["foot_traffic", "transaction_count", "net_sales"]].sum())
        wk["conv"] = wk.transaction_count / wk.foot_traffic * 100
        self.panel = wk.merge(oos, on=["store_id", "fiscal_week"])
        X = fixed_effects(self.panel, ["store_id"])
        X["oos_rate"] = self.panel.oos_rate
        self.fit = ols(self.panel.conv.to_numpy(), X)
        self.beta, self.beta_se = self.fit.get("oos_rate")
        self.oos_min, self.oos_max = float(self.panel.oos_rate.min()), float(self.panel.oos_rate.max())

    def descriptor(self) -> dict:
        ds = self.ds
        return {
            "key": KEY, "name": "In-stock what-if", "kind": "simulation", "version": VERSION,
            "description": "Estimates how conversion, transactions and net sales change if the out-of-stock rate "
                           "changes, overall or for one product category, per average week compared with a "
                           "baseline of actual weeks. Learned from how conversion moved with the out-of-stock rate "
                           "week to week within each store.",
            "inputs": {
                "type": "object", "additionalProperties": False,
                "properties": {
                    "store_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                                  "description": "Stores in the scenario (default: all the caller may see)."},
                    "target_oos_rate_pct": {"type": "number", "minimum": 0, "maximum": 50,
                                            "description": "Out-of-stock rate to reach, in percent (3 = 3%). Use "
                                                           "this OR oos_change_pts."},
                    "oos_change_pts": {"type": "number", "minimum": -50, "maximum": 50,
                                       "description": "Change in the out-of-stock rate in percentage points "
                                                      "(-2 = two points lower). Use this OR target_oos_rate_pct."},
                    "category": {"type": "string", "enum": list(ds.categories),
                                 "description": "Apply the change to this product category only (default: all)."},
                    "first_week": {"type": "integer", "minimum": ds.first_week, "maximum": ds.last_week,
                                   "description": f"First fiscal week of the baseline (default {ds.first_week})."},
                    "last_week": {"type": "integer", "minimum": ds.first_week, "maximum": ds.last_week,
                                  "description": f"Last fiscal week of the baseline (default {ds.last_week})."},
                    "breakdown": {"type": "string", "enum": ["total", "by_store"], "default": "total",
                                  "description": "Selected stores combined, or one block of metrics per store."},
                },
            },
            "scope_input": "store_ids",
            "outputs": {"columns": SCENARIO_OUTPUTS},
            "examples": ["If out-of-stocks drop to 3%, what does conversion do?",
                         "What is fixing footwear stock-outs worth in sales?",
                         "What if our out-of-stock rate went up 2 points?"],
            "training": {"data": "weekly out-of-stock rate (fact_inventory_weekly) and conversion (fact_store_daily)",
                         "period": ds.period(), "stores": list(ds.stores),
                         "metrics": {"conversion_pts_per_oos_pt": round(self.beta, 3),
                                     "se": round(self.beta_se, 3), "r2": round(self.fit.r2, 3),
                                     "observations": self.fit.n,
                                     "observed_oos_rate_pct": [round(self.oos_min, 1), round(self.oos_max, 1)]}},
            "limitations": [
                "Association learned from one quarter, driven largely by the weeks with supply disruptions; other "
                "things that changed in those weeks may be part of the effect.",
                "Traffic and average transaction value are held constant.",
                "Rates outside the observed range are extrapolations."],
        }

    def predict(self, inputs: dict) -> Prediction:
        ds = self.ds
        stores = check_stores(inputs.get("store_ids"), ds.stores)
        target, change = inputs.get("target_oos_rate_pct"), inputs.get("oos_change_pts")
        if (target is None) == (change is None):
            raise InputError("Give exactly one of target_oos_rate_pct (e.g. 3) or oos_change_pts (e.g. -2).")
        category = inputs.get("category")
        if category and category not in ds.categories:
            raise InputError(f"Unknown category '{category}'. Categories: {', '.join(ds.categories)}.")
        first, last = check_weeks(inputs.get("first_week"), inputs.get("last_week"), ds.first_week, ds.last_week,
                                  ds.first_week)
        n_weeks = last - first + 1
        p = self.panel[self.panel.store_id.isin(stores) & self.panel.fiscal_week.between(first, last)]
        c = self.oos_cat[self.oos_cat.store_id.isin(stores) & self.oos_cat.fiscal_week.between(first, last)]

        def per_store(s: str) -> dict:
            g, cs = p[p.store_id == s], c[c.store_id == s]
            base_rate = g.oos_days.sum() / (g.sku_weeks.sum() * 7) * 100
            if category:
                cc = cs[cs.category == category]
                cat_rate = cc.oos_days.sum() / (cc.sku_weeks.sum() * 7) * 100
                new_cat = target if target is not None else max(0.0, cat_rate + change)
                delta = (new_cat - cat_rate) * cc.sku_weeks.sum() / g.sku_weeks.sum()
            else:
                delta = (target - base_rate) if target is not None else max(-base_rate, change)
            return {"traffic": g.foot_traffic.sum(), "tx": g.transaction_count.sum(), "sales": g.net_sales.sum(),
                    "rate": base_rate, "delta": delta}

        base = {s: per_store(s) for s in stores}

        def combine(keys: list[str], beta: float) -> dict:
            traffic = sum(base[s]["traffic"] for s in keys)
            tx = sum(base[s]["tx"] for s in keys)
            sales = sum(base[s]["sales"] for s in keys)
            new_tx = sum(base[s]["traffic"] * max(0.0, base[s]["tx"] / base[s]["traffic"] + beta * base[s]["delta"] / 100)
                         for s in keys)
            new_sales = sum(base[s]["sales"] / base[s]["tx"] *
                            base[s]["traffic"] * max(0.0, base[s]["tx"] / base[s]["traffic"] + beta * base[s]["delta"] / 100)
                            for s in keys)
            sku = {s: p[p.store_id == s].sku_weeks.sum() for s in keys}
            rate = sum(base[s]["rate"] * sku[s] for s in keys) / sum(sku.values())
            new_rate = sum((base[s]["rate"] + base[s]["delta"]) * sku[s] for s in keys) / sum(sku.values())
            return {"traffic": traffic, "tx": tx, "sales": sales, "new_tx": new_tx, "new_sales": new_sales,
                    "rate": rate, "new_rate": new_rate}

        lo_b, hi_b = self.beta - Z80 * self.beta_se, self.beta + Z80 * self.beta_se
        groups = [(scope_label(stores), stores)]
        if (inputs.get("breakdown") or "total") == "by_store" and len(stores) > 1:
            groups = [(s, [s]) for s in stores] + groups
        rows: list[dict] = []
        for scope, keys in groups:
            m, lo, hi = combine(keys, self.beta), combine(keys, lo_b), combine(keys, hi_b)
            conv = lambda x, k: x[k] / x["traffic"] * 100
            rows += [r.as_row(scope) for r in [
                MetricRow("Out-of-stock rate", "percent", m["rate"], m["new_rate"], digits=2),
                MetricRow("Conversion rate", "percent", conv(m, "tx"), conv(m, "new_tx"), conv(lo, "new_tx"),
                          conv(hi, "new_tx"), digits=2),
                MetricRow("Transactions per week", "count", m["tx"] / n_weeks, m["new_tx"] / n_weeks,
                          lo["new_tx"] / n_weeks, hi["new_tx"] / n_weeks),
                MetricRow("Net sales per week", "usd", m["sales"] / n_weeks, m["new_sales"] / n_weeks,
                          lo["new_sales"] / n_weeks, hi["new_sales"] / n_weeks)]]

        total = {r["metric"]: r for r in rows if r["scope"] == scope_label(stores)}
        new_rates = [b["rate"] + b["delta"] for b in base.values()]
        warnings = []
        if min(new_rates) < self.oos_min - 0.25 or max(new_rates) > self.oos_max + 0.25:
            warnings.append(f"The scenario's out-of-stock rate is outside the range seen in the history "
                            f"({self.oos_min:.1f}%-{self.oos_max:.1f}% per store-week): this is an extrapolation.")
        if any(b["delta"] > 0 for b in base.values()) and target is not None:
            warnings.append("The target is above the current out-of-stock rate for at least one store, so the "
                            "scenario makes in-stock worse there.")
        what = (f"{category} out-of-stock rate " if category else "out-of-stock rate ") + (
            f"to {target:g}%" if target is not None else f"{change:+g} pts")
        summary = {"scenario": what, "baseline_weeks": f"{first}-{last}",
                   "oos_rate_baseline": total["Out-of-stock rate"]["baseline"],
                   "oos_rate_scenario": total["Out-of-stock rate"]["scenario"],
                   "conversion_baseline": total["Conversion rate"]["baseline"],
                   "conversion_scenario": total["Conversion rate"]["scenario"],
                   "net_sales_change_per_week": total["Net sales per week"]["change"],
                   "net_sales_change_low": round(total["Net sales per week"]["scenario_low"] -
                                                 total["Net sales per week"]["baseline"], 0),
                   "net_sales_change_high": round(total["Net sales per week"]["scenario_high"] -
                                                  total["Net sales per week"]["baseline"], 0),
                   "conversion_pts_per_oos_pt": round(self.beta, 3)}
        return Prediction(
            title=f"Out-of-stock {what.split('rate ', 1)[1]}{' (' + category + ')' if category else ''}: impact per "
                  f"week ({', '.join(stores)})",
            columns=SCENARIO_COLUMNS, rows=rows, summary=summary, warnings=warnings,
            assumptions=[f"Baseline: actual fiscal weeks {first}-{last}, shown per average week.",
                         f"Each point of out-of-stock rate moves conversion by {self.beta:.3f} points "
                         f"(±{self.beta_se:.3f}), learned within stores week to week.",
                         "Traffic and average transaction value held constant."
                         + (f" The {category} change moves the overall rate by that category's share of SKU-weeks."
                            if category else "")])

