"""Weekly net sales forecast per store: damped-trend exponential smoothing with 80% prediction intervals.

    weekly net sales per store (history) ─► Holt's linear method with a damped trend, parameters chosen by
                                            one-step-ahead squared error (grid search)
                                        ─► forecast h weeks ahead, interval from the one-step error variance
                                            (ETS(A,Ad,N) variance formula), widening with the horizon

A statistical baseline on purpose: with one quarter of history there is no seasonality to learn, and an
explainable, honest baseline (with its backtest error next to a naive benchmark) is the right first model.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from model_host.common import Z80, InputError, Prediction, check_stores
from model_host.data import Dataset

KEY = "sales-forecast"
VERSION = "1.0.0"
MAX_HORIZON = 13
BACKTEST_WEEKS = 3


@dataclass
class Holt:
    alpha: float
    beta: float
    phi: float
    level: float
    trend: float
    sigma: float

    def forecast(self, h: int) -> tuple[np.ndarray, np.ndarray]:
        """Point forecasts and standard deviations for steps 1..h."""
        phis = np.cumsum([self.phi ** i for i in range(1, h + 1)])           # phi + phi^2 + ... + phi^j
        mean = self.level + phis * self.trend
        c = self.alpha * (1 + self.beta * phis)                               # error weights c_j
        var = self.sigma ** 2 * np.concatenate([[1.0], 1 + np.cumsum(c[:-1] ** 2)])
        return mean, np.sqrt(var)


def _run(y: np.ndarray, a: float, b: float, phi: float) -> tuple[float, float, float]:
    level, trend, sse = y[0], 0.0, 0.0
    for t in range(1, len(y)):
        pred = level + phi * trend
        sse += (y[t] - pred) ** 2
        new_level = a * y[t] + (1 - a) * pred
        trend = b * (new_level - level) + (1 - b) * phi * trend
        level = new_level
    return level, trend, sse


def fit_holt(y: np.ndarray) -> Holt:
    if len(y) < 4:
        raise InputError("At least 4 weeks of history are needed to forecast.")
    best = None
    for a in np.linspace(0.1, 0.9, 9):
        for b in (0.0, 0.05, 0.1, 0.2, 0.3):
            for phi in (0.8, 0.9, 0.98):
                level, trend, sse = _run(y, a, b, phi)
                if best is None or sse < best[0]:
                    best = (sse, a, b, phi, level, trend)
    sse, a, b, phi, level, trend = best
    dof = max(1, len(y) - 1 - 3)
    return Holt(float(a), float(b), float(phi), float(level), float(trend), float(np.sqrt(sse / dof)))


class SalesForecast:
    def __init__(self, ds: Dataset):
        self.ds = ds
        self.weekly = (ds.daily.groupby(["store_id", "fiscal_week"], as_index=False).net_sales.sum()
                       .merge(ds.weeks, on="fiscal_week"))
        self.fits = {s: fit_holt(g.sort_values("fiscal_week").net_sales.to_numpy())
                     for s, g in self.weekly.groupby("store_id")}
        self.metrics = self._backtest()

    def _backtest(self) -> dict:
        """Fit on all but the last BACKTEST_WEEKS weeks, forecast them; MAPE vs a naive last-4-week average."""
        errs, naive = [], []
        for _, g in self.weekly.groupby("store_id"):
            y = g.sort_values("fiscal_week").net_sales.to_numpy()
            train, test = y[:-BACKTEST_WEEKS], y[-BACKTEST_WEEKS:]
            mean, _ = fit_holt(train).forecast(BACKTEST_WEEKS)
            errs += list(np.abs(mean - test) / test)
            naive += list(np.abs(train[-4:].mean() - test) / test)
        return {"backtest_weeks": BACKTEST_WEEKS, "mape_pct": round(float(np.mean(errs)) * 100, 1),
                "naive_mape_pct": round(float(np.mean(naive)) * 100, 1)}

    def descriptor(self) -> dict:
        ds = self.ds
        return {
            "key": KEY, "name": "Weekly sales forecast", "kind": "forecast", "version": VERSION,
            "description": "Forecasts weekly net sales per store for the weeks after the latest week of data, with "
                           "80% prediction intervals. A statistical baseline (damped-trend exponential smoothing on "
                           "weekly net sales); it does not know about promotions, holidays or events ahead.",
            "inputs": {
                "type": "object", "additionalProperties": False,
                "properties": {
                    "store_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                                  "description": "Stores to forecast (default: all the caller may see)."},
                    "horizon_weeks": {"type": "integer", "minimum": 1, "maximum": MAX_HORIZON, "default": 4,
                                      "description": "How many weeks ahead to forecast, starting the week after "
                                                     f"fiscal week {ds.last_week}."},
                    "breakdown": {"type": "string", "enum": ["by_store", "total"], "default": "by_store",
                                  "description": "One series per store, or the selected stores combined."},
                    "history_weeks": {"type": "integer", "minimum": 0, "maximum": 13, "default": 8,
                                      "description": "Weeks of actuals to include before the forecast (for context "
                                                     "and charts)."},
                },
            },
            "scope_input": "store_ids",
            "outputs": {"columns": [
                {"name": "series", "type": "string", "description": "Store id, or 'Total' for the combined series"},
                {"name": "fiscal_week", "type": "integer", "description": "Fiscal week (NRF 4-5-4)"},
                {"name": "week_start_date", "type": "date", "description": "Sunday the week starts"},
                {"name": "type", "type": "string", "description": "actual or forecast"},
                {"name": "net_sales", "type": "number", "description": "Actual or forecast net sales (USD)"},
                {"name": "lower", "type": "number", "description": "Forecast: lower end of the 80% interval"},
                {"name": "upper", "type": "number", "description": "Forecast: upper end of the 80% interval"}]},
            "examples": ["What will sales look like over the next 4 weeks?",
                         "Forecast net sales for the rest of the year by store",
                         "What is S102 likely to sell next week?"],
            "training": {"data": "weekly net sales per store (fact_store_daily)", "period": ds.period(),
                         "stores": list(ds.stores), "metrics": self.metrics,
                         "parameters": {s: {"alpha": f.alpha, "beta": f.beta, "phi": f.phi,
                                            "sigma_usd": round(f.sigma, 0)} for s, f in self.fits.items()}},
            "limitations": [
                "Learns from one quarter of history: no yearly seasonality (holiday peak), so later weeks of a "
                "long horizon are a trend baseline, not a seasonal forecast.",
                "Does not know about planned promotions, events, openings or closures.",
                "The combined interval assumes store errors are independent."],
        }

    def predict(self, inputs: dict) -> Prediction:
        stores = check_stores(inputs.get("store_ids"), self.ds.stores)
        h = int(inputs.get("horizon_weeks") or 4)
        if not 1 <= h <= MAX_HORIZON:
            raise InputError(f"horizon_weeks must be 1-{MAX_HORIZON}.")
        hist_n = int(inputs.get("history_weeks", 8))
        breakdown = inputs.get("breakdown") or "by_store"
        last = self.ds.last_week
        last_start = self.ds.weeks.week_start_date.max()
        weeks = [(last + i, (last_start + pd.Timedelta(weeks=i)).date().isoformat()) for i in range(1, h + 1)]

        series: dict[str, tuple[np.ndarray, np.ndarray]] = {s: self.fits[s].forecast(h) for s in stores}
        hist = self.weekly[self.weekly.store_id.isin(stores) & (self.weekly.fiscal_week > last - hist_n)]
        rows: list[dict] = []
        if breakdown == "total" and len(stores) > 1:
            mean = sum(m for m, _ in series.values())
            sd = np.sqrt(sum(s ** 2 for _, s in series.values()))
            series = {"Total": (mean, sd)}
            hist = hist.groupby(["fiscal_week", "week_start_date"], as_index=False).net_sales.sum().assign(store_id="Total")
        for r in hist.sort_values(["store_id", "fiscal_week"]).itertuples():
            rows.append({"series": r.store_id, "fiscal_week": int(r.fiscal_week),
                         "week_start_date": r.week_start_date.date().isoformat(), "type": "actual",
                         "net_sales": round(float(r.net_sales), 2), "lower": None, "upper": None})
        for name, (mean, sd) in series.items():
            for (wk, start), m, s in zip(weeks, mean, sd):
                rows.append({"series": name, "fiscal_week": wk, "week_start_date": start, "type": "forecast",
                             "net_sales": round(float(m), 2), "lower": round(float(m - Z80 * s), 2),
                             "upper": round(float(m + Z80 * s), 2)})

        fc = [r for r in rows if r["type"] == "forecast"]
        total = sum(r["net_sales"] for r in fc)
        recent = self.weekly[self.weekly.store_id.isin(stores) & (self.weekly.fiscal_week > last - 4)]
        recent_avg = float(recent.net_sales.sum()) / 4
        all_sd = np.sqrt(sum((sd ** 2).sum() for _, sd in series.values()))   # sum over weeks (independent errors)
        summary = {"first_forecast_week": last + 1, "last_forecast_week": last + h,
                   "forecast_total_net_sales": round(total, 0),
                   "forecast_total_lower": round(total - Z80 * float(all_sd), 0),
                   "forecast_total_upper": round(total + Z80 * float(all_sd), 0),
                   "forecast_avg_week": round(total / h, 0), "last_4_weeks_avg_week": round(recent_avg, 0),
                   "change_vs_last_4_weeks_pct": round((total / h / recent_avg - 1) * 100, 1),
                   "backtest_mape_pct": self.metrics["mape_pct"]}
        warnings = []
        if h > 6:
            warnings.append(f"Horizon of {h} weeks: beyond about 6 weeks the forecast is a trend baseline only "
                            "(no seasonal or holiday pattern was learned), so treat later weeks with care.")
        title = (f"Net sales forecast, fiscal weeks {last + 1}-{last + h}" if h > 1 else
                 f"Net sales forecast, fiscal week {last + 1}") + f" ({', '.join(stores)})"
        return Prediction(
            title=title, columns=["series", "fiscal_week", "week_start_date", "type", "net_sales", "lower", "upper"],
            rows=rows, summary=summary, warnings=warnings,
            assumptions=[f"Trained on {self.ds.period()}; the forecast starts the week after the latest data.",
                         f"Backtest on the last {BACKTEST_WEEKS} weeks: average error {self.metrics['mape_pct']}% "
                         f"(a naive recent-average forecast: {self.metrics['naive_mape_pct']}%).",
                         "No promotions, events or seasonality ahead are modelled."])
