"""Training data for the reference models: the host's own copy of the operational data (CSV extracts).

A real deployment would read a feature store or the lakehouse; the shape of the models doesn't change.
MODEL_HOST_DATA_DIR overrides the folder (default: the use-case pack's data folder).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pandas as pd

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "data"      # the pack's CSV extracts


@dataclass(frozen=True)
class Dataset:
    daily: pd.DataFrame          # store x day: traffic, transactions, sales, labor
    inventory: pd.DataFrame      # store x sku x week: days out of stock (+ category)
    weeks: pd.DataFrame          # fiscal_week -> week_start_date
    stores: tuple[str, ...]
    categories: tuple[str, ...]

    @property
    def first_week(self) -> int:
        return int(self.weeks.fiscal_week.min())

    @property
    def last_week(self) -> int:
        return int(self.weeks.fiscal_week.max())

    def period(self) -> str:
        w = self.weeks
        return (f"fiscal weeks {self.first_week}-{self.last_week} "
                f"({w.week_start_date.min().date()} to {(w.week_start_date.max() + pd.Timedelta(days=6)).date()})")


def data_dir() -> Path:
    return Path(os.getenv("MODEL_HOST_DATA_DIR") or DEFAULT_DIR)


@lru_cache
def load() -> Dataset:
    d = data_dir()
    daily = pd.read_csv(d / "fact_store_daily.csv", parse_dates=["business_date"])
    inv = pd.read_csv(d / "fact_inventory_weekly.csv", parse_dates=["week_start_date"])
    prod = pd.read_csv(d / "dim_product.csv", usecols=["sku", "category"])
    inv = inv.merge(prod, on="sku", how="left")
    weeks = (daily.groupby("fiscal_week", as_index=False).business_date.min()
             .rename(columns={"business_date": "week_start_date"}))
    return Dataset(daily=daily, inventory=inv, weeks=weeks,
                   stores=tuple(sorted(daily.store_id.unique())),
                   categories=tuple(sorted(prod.category.dropna().unique())))
