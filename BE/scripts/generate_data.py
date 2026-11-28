"""
Synthetic silver-layer data generator for Cascade Ridge Outfitters (fictional).

Business context
----------------
A specialty outdoor retailer. One district ("Puget Sound", D10) with 4 stores.
Period: FY2026 Q3 on an NRF 4-5-4 calendar -> fiscal weeks 27-39,
Sun 2026-08-02 .. Sat 2026-10-31 (91 days, 13 weeks).

Embedded storylines (so the data has real, discoverable insights):
  * S101 Seattle Flagship - Kestrel footwear vendor delay (wk 29-32) -> footwear
    out-of-stocks (district-wide, S101 most exposed: ran lean), lost sales, conversion
    dip, misses plan. Then wk 33-36 elevated price-match / service-recovery discounts on
    Footwear & Electronics -> margin below plan.
  * S102 Bellevue - healthy store, beats plan, strong camping/electronics.
  * S103 Tacoma Mall - structurally low conversion (mall traffic) and
    over-scheduled weekday labor in wk 27-33 (low SPLH); schedule corrected wk 34+.
    Power outage on Tue 2026-09-22.
  * S104 Everett - newer store: high shrink (high-theft SKUs), high turnover,
    overtime after wk 34 from open positions, aggressive plan it misses.
  * District-wide: Labor Day camping sale (wk 31-32), "Fall Gear Up" promo
    (wk 37-38), late-season camping clearance (wk 38-39), PNW rain season driving
    outerwear in October, atmospheric-river weekend 2026-10-24/25.

Run:  uv run python scripts/generate_data.py
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 20261127
rng = np.random.default_rng(SEED)

ROOT = Path(__file__).resolve().parents[2]  # repo root (BE/scripts/..)
OUT = ROOT / "data" / "structured"
SEC = ROOT / "data" / "security"

# --------------------------------------------------------------------------------------
# Calendar (NRF 4-5-4, FY2026 starts Sun 2026-02-01)
# --------------------------------------------------------------------------------------
FY_START = date(2026, 2, 1)
WEEKS = list(range(27, 40))  # 27..39
FISCAL_MONTH = {**{w: "August" for w in range(27, 31)},
                **{w: "September" for w in range(31, 36)},
                **{w: "October" for w in range(36, 40)}}


def week_start(w: int) -> date:
    return FY_START + timedelta(days=(w - 1) * 7)


DAYS = [week_start(27) + timedelta(days=i) for i in range(91)]
DOW_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
DOW_TRAFFIC = [1.18, 0.80, 0.76, 0.84, 0.92, 1.10, 1.40]  # index 0 = Sunday


def fiscal_week_of(d: date) -> int:
    return (d - FY_START).days // 7 + 1


# --------------------------------------------------------------------------------------
# Stores
# --------------------------------------------------------------------------------------
@dataclass
class Store:
    store_id: str
    store_name: str
    store_format: str
    city: str
    postal_code: str
    sq_footage: int
    open_date: date
    operating_hours: str
    scale: float            # demand scale vs reference assortment
    affinity: dict          # category demand multipliers
    conv_target: float      # baseline conversion
    atv_target: float       # baseline avg transaction value
    labor_pct_std: float    # standard labor % of sales used to build schedules
    wage: float             # blended loaded hourly rate
    shrink_rate: float      # base shrink as fraction of units sold
    phantom_oos_p: float    # prob. of on-shelf OOS despite stock (execution)
    plan_bias: float        # plan / expected demand


STORES = [
    Store("S101", "Seattle Downtown Flagship", "Flagship", "Seattle", "98101", 28000,
          date(2014, 4, 12), "09:00-21:00", 1.45,
          {"Electronics": 1.30, "Outerwear": 1.15, "Camping": 0.85},
          0.235, 104.0, 0.098, 26.40, 0.0095, 0.11, 1.00),
    Store("S102", "Bellevue Crossroads", "Suburban", "Bellevue", "98004", 18000,
          date(2017, 9, 23), "10:00-21:00", 1.22,
          {"Camping": 1.25, "Packs & Hydration": 1.10, "Electronics": 1.15},
          0.275, 118.0, 0.092, 23.10, 0.0075, 0.075, 0.965),
    Store("S103", "Tacoma Mall", "Mall", "Tacoma", "98409", 12000,
          date(2019, 5, 4), "10:00-20:00", 0.60,
          {"Apparel": 1.20, "Accessories": 1.25, "Footwear": 1.10, "Camping": 0.70,
           "Electronics": 0.80},
          0.172, 82.0, 0.112, 22.40, 0.0125, 0.13, 1.02),
    Store("S104", "Everett Marketplace", "Power Center", "Everett", "98208", 15000,
          date(2024, 3, 16), "10:00-21:00", 0.56,
          {"Camping": 1.20},
          0.238, 96.0, 0.112, 22.10, 0.0230, 0.17, 1.055),
]
STORE_BY_ID = {s.store_id: s for s in STORES}

# --------------------------------------------------------------------------------------
# Products: (sku, name, category, subcategory, brand, vendor, cost, price,
#            ref weekly units, season profile, theft tier, case pack)
# --------------------------------------------------------------------------------------
PRODUCTS = [
    ("FW-1001", "Kestrel Summit Mid WP Hiking Boot - Men's", "Footwear", "Hiking Boots", "Kestrel", "Kestrel Brands Inc.", 104.00, 189.99, 22, "core", "Standard", 6),
    ("FW-1002", "Kestrel Summit Mid WP Hiking Boot - Women's", "Footwear", "Hiking Boots", "Kestrel", "Kestrel Brands Inc.", 104.00, 189.99, 21, "core", "Standard", 6),
    ("FW-1003", "Kestrel Vector Trail Runner - Men's", "Footwear", "Trail Running", "Kestrel", "Kestrel Brands Inc.", 77.00, 139.99, 26, "core", "Standard", 6),
    ("FW-1004", "Kestrel Vector Trail Runner - Women's", "Footwear", "Trail Running", "Kestrel", "Kestrel Brands Inc.", 77.00, 139.99, 25, "core", "Standard", 6),
    ("FW-1005", "Ridgeline Camp Sandal - Unisex", "Footwear", "Sandals", "Ridgeline", "Cascade Ridge Private Label", 27.50, 59.99, 24, "summer", "Standard", 6),
    ("FW-1006", "Ridgeline Junior Hiker - Kids'", "Footwear", "Kids Footwear", "Ridgeline", "Cascade Ridge Private Label", 36.00, 74.99, 10, "school", "Standard", 6),
    ("OW-2001", "Ridgeline Stormline 2.5L Rain Jacket - Men's", "Outerwear", "Rain Shells", "Ridgeline", "Cascade Ridge Private Label", 54.00, 129.99, 24, "rain", "Standard", 4),
    ("OW-2002", "Ridgeline Stormline 2.5L Rain Jacket - Women's", "Outerwear", "Rain Shells", "Ridgeline", "Cascade Ridge Private Label", 54.00, 129.99, 26, "rain", "Standard", 4),
    ("OW-2003", "AlpenTrek Thermal 800-Fill Down Jacket", "Outerwear", "Insulated Jackets", "AlpenTrek", "AlpenTrek Outdoor GmbH", 128.00, 279.99, 9, "winter", "Standard", 4),
    ("OW-2004", "Ridgeline Polar 200 Fleece Jacket", "Outerwear", "Fleece", "Ridgeline", "Cascade Ridge Private Label", 30.00, 79.99, 38, "rain", "Standard", 6),
    ("OW-2005", "AlpenTrek Guide Softshell Jacket", "Outerwear", "Softshells", "AlpenTrek", "AlpenTrek Outdoor GmbH", 78.00, 169.99, 10, "rain", "Standard", 4),
    ("OW-2006", "AlpenTrek Down Vest", "Outerwear", "Insulated Jackets", "AlpenTrek", "AlpenTrek Outdoor GmbH", 66.00, 149.99, 10, "winter", "Standard", 4),
    ("AP-3001", "Ridgeline Merino 200 Base Layer Crew", "Apparel", "Base Layers", "Ridgeline", "Cascade Ridge Private Label", 36.00, 89.99, 22, "winter", "Standard", 6),
    ("AP-3002", "Ridgeline Merino 200 Base Layer Bottom", "Apparel", "Base Layers", "Ridgeline", "Cascade Ridge Private Label", 32.00, 79.99, 16, "winter", "Standard", 6),
    ("AP-3003", "Ridgeline Trailhead Convertible Pant", "Apparel", "Pants", "Ridgeline", "Cascade Ridge Private Label", 28.50, 74.99, 32, "core", "Standard", 6),
    ("AP-3004", "Ridgeline Trek Short", "Apparel", "Shorts", "Ridgeline", "Cascade Ridge Private Label", 18.50, 49.99, 38, "summer", "Standard", 6),
    ("AP-3005", "Summitwool Hiking Crew Sock (2-Pack)", "Apparel", "Socks", "Summitwool", "Summitwool LLC", 8.75, 24.99, 280, "core", "High", 12),
    ("CP-4001", "Basecamp Co. Trailfinder 2P Backpacking Tent", "Camping", "Tents", "Basecamp Co.", "Basecamp Co.", 162.00, 299.99, 7, "camping", "Standard", 2),
    ("CP-4002", "Basecamp Co. Homestead 4P Family Tent", "Camping", "Tents", "Basecamp Co.", "Basecamp Co.", 192.00, 349.99, 5, "camping", "Standard", 2),
    ("CP-4003", "Basecamp Co. Ember 30F Synthetic Sleeping Bag", "Camping", "Sleeping Bags", "Basecamp Co.", "Basecamp Co.", 64.00, 129.99, 12, "camping", "Standard", 4),
    ("CP-4004", "Basecamp Co. Loft Insulated Sleeping Pad", "Camping", "Sleeping Pads", "Basecamp Co.", "Basecamp Co.", 57.00, 119.99, 12, "camping", "Standard", 4),
    ("CP-4005", "Basecamp Co. Flash 2-Burner Camp Stove", "Camping", "Camp Kitchen", "Basecamp Co.", "Basecamp Co.", 57.00, 109.99, 9, "camping", "Standard", 4),
    ("CP-4006", "Ridgeline 45QT Rotomolded Cooler", "Camping", "Coolers", "Ridgeline", "Cascade Ridge Private Label", 124.00, 249.99, 5, "summer", "Standard", 2),
    ("CP-4007", "Ridgeline Lounger Camp Chair", "Camping", "Camp Furniture", "Ridgeline", "Cascade Ridge Private Label", 21.00, 49.99, 34, "summer", "Standard", 6),
    ("PH-5001", "AlpenTrek Ascent 24L Daypack", "Packs & Hydration", "Daypacks", "AlpenTrek", "AlpenTrek Outdoor GmbH", 44.00, 99.99, 24, "school", "Standard", 4),
    ("PH-5002", "AlpenTrek Expedition 65L Backpack", "Packs & Hydration", "Backpacking Packs", "AlpenTrek", "AlpenTrek Outdoor GmbH", 135.00, 279.99, 5, "camping", "Standard", 2),
    ("PH-5003", "Ridgeline Carbon Trekking Poles (Pair)", "Packs & Hydration", "Trekking Poles", "Ridgeline", "Cascade Ridge Private Label", 56.00, 129.99, 11, "core", "Standard", 4),
    ("PH-5004", "Ridgeline 3L Hydration Reservoir", "Packs & Hydration", "Hydration", "Ridgeline", "Cascade Ridge Private Label", 13.50, 34.99, 38, "summer", "Standard", 6),
    ("PH-5005", "ClearFlow Squeeze Water Filter", "Packs & Hydration", "Water Treatment", "ClearFlow", "ClearFlow Systems", 21.50, 44.99, 24, "camping", "High", 6),
    ("EL-6001", "TrailTech Apex GPS Multisport Watch", "Electronics", "GPS Watches", "TrailTech", "TrailTech Devices", 312.00, 449.99, 5, "core", "High", 2),
    ("EL-6002", "TrailTech Beam 400 Rechargeable Headlamp", "Electronics", "Lighting", "TrailTech", "TrailTech Devices", 29.50, 54.99, 58, "dark", "High", 6),
    ("EL-6003", "TrailTech SolarPeak 20W Solar Charger", "Electronics", "Power", "TrailTech", "TrailTech Devices", 54.00, 89.99, 6, "camping", "Standard", 4),
    ("EL-6004", "TrailTech Relay Satellite Messenger", "Electronics", "Communication", "TrailTech", "TrailTech Devices", 242.00, 349.99, 3, "core", "High", 2),
    ("AC-7001", "Ridgeline 32oz Insulated Bottle", "Accessories", "Drinkware", "Ridgeline", "Cascade Ridge Private Label", 12.50, 34.99, 165, "core", "Standard", 12),
    ("AC-7002", "Ridgeline Merino Beanie", "Accessories", "Headwear", "Ridgeline", "Cascade Ridge Private Label", 9.50, 29.99, 60, "winter", "Standard", 12),
    ("AC-7003", "Ridgeline Trail Glove", "Accessories", "Gloves", "Ridgeline", "Cascade Ridge Private Label", 14.50, 39.99, 36, "winter", "Standard", 12),
    ("AC-7004", "Glacier Optics Polarized Sunglasses", "Accessories", "Eyewear", "Glacier Optics", "Glacier Optics Co.", 37.00, 89.99, 15, "summer", "High", 6),
    ("AC-7005", "Ridgeline Adventure First Aid Kit", "Accessories", "Safety", "Ridgeline", "Cascade Ridge Private Label", 16.50, 39.99, 30, "camping", "Standard", 6),
    ("AC-7006", "TrailTech Forge 14-in-1 Multitool", "Accessories", "Tools", "TrailTech", "TrailTech Devices", 39.00, 79.99, 13, "core", "High", 6),
    ("AC-7007", "Ridgeline 20L Roll-Top Dry Bag", "Accessories", "Dry Storage", "Ridgeline", "Cascade Ridge Private Label", 10.50, 29.99, 46, "rain", "Standard", 12),
]
PCOLS = ["sku", "product_name", "category", "subcategory", "brand", "vendor_name", "unit_cost",
         "list_price", "ref_units", "season", "theft_risk_tier", "case_pack"]
products = pd.DataFrame(PRODUCTS, columns=PCOLS)


def lin(a: float, b: float) -> list[float]:
    return list(np.linspace(a, b, 13))


SEASON = {  # index i -> fiscal week 27+i
    "core":    [1.00, 1.02, 1.05, 1.00, 0.98, 1.02, 0.95, 0.94, 0.96, 0.98, 1.04, 1.00, 0.98],
    "school":  [1.25, 1.30, 1.28, 1.15, 1.00, 0.95, 0.90, 0.88, 0.88, 0.90, 0.92, 0.90, 0.88],
    "summer":  lin(1.35, 0.30),
    "winter":  lin(0.35, 1.65),
    "rain":    [0.48, 0.50, 0.53, 0.58, 0.66, 0.76, 0.88, 0.98, 1.08, 1.20, 1.38, 1.52, 1.60],
    "camping": [1.35, 1.35, 1.30, 1.25, 1.20, 1.15, 0.90, 0.80, 0.70, 0.62, 0.55, 0.50, 0.45],
    "dark":    lin(0.85, 1.30),
}

# Baseline discount (coupons, price-match, employee/loyalty) and returns by category
BASE_DISC = {"Footwear": 0.040, "Outerwear": 0.045, "Apparel": 0.050, "Camping": 0.045,
             "Packs & Hydration": 0.040, "Electronics": 0.030, "Accessories": 0.035}
RETURN_RATE = {"Footwear": 0.070, "Outerwear": 0.060, "Apparel": 0.045, "Camping": 0.035,
               "Packs & Hydration": 0.030, "Electronics": 0.050, "Accessories": 0.020}

# Promotions: (category, week) -> (blended discount rate, demand lift)
PROMOS: dict[tuple[str, int], tuple[float, float]] = {}
for w, d, l in [(31, 0.12, 1.25), (32, 0.15, 1.30)]:                     # Labor Day camping sale
    PROMOS[("Camping", w)] = (d, l)
for w in (37, 38):                                                     # Fall Gear Up
    PROMOS[("Outerwear", w)] = (0.20, 1.35)
    PROMOS[("Apparel", w)] = (0.18, 1.28)
    PROMOS[("Footwear", w)] = (0.15, 1.22)
for w, d, l in [(38, 0.26, 1.40), (39, 0.30, 1.45)]:                     # camping clearance
    PROMOS[("Camping", w)] = (d, l)
PROMO_NAME = {31: "Labor Day Camping Sale", 32: "Labor Day Camping Sale",
              37: "Fall Gear Up", 38: "Fall Gear Up + Camping Clearance",
              39: "Camping Clearance"}

# Daily traffic events: (store or None for all, date) -> multiplier
EVENTS: dict[tuple[str | None, date], float] = {
    (None, date(2026, 9, 5)): 1.30, (None, date(2026, 9, 6)): 1.22, (None, date(2026, 9, 7)): 1.45,  # Labor Day wknd (Mon holiday)
    (None, date(2026, 10, 24)): 0.72, (None, date(2026, 10, 25)): 0.78,  # atmospheric river
    (None, date(2026, 10, 31)): 0.86,                                      # Halloween
    ("S103", date(2026, 9, 22)): 0.45,                                     # Tacoma Mall power outage
}
for d in DAYS:
    if fiscal_week_of(d) in (37, 38) and d.weekday() in (4, 5, 6):  # Fall Gear Up weekends (Fri-Sun)
        EVENTS.setdefault((None, d), 1.12)


def event_mult(store_id: str, d: date) -> float:
    return EVENTS.get((store_id, d), 1.0) * EVENTS.get((None, d), 1.0)


def dow_idx(d: date) -> int:  # Sunday = 0
    return (d.weekday() + 1) % 7


def week_event_factor(store_id: str, w: int) -> float:
    days = [week_start(w) + timedelta(days=i) for i in range(7)]
    base = sum(DOW_TRAFFIC[dow_idx(d)] for d in days)
    return sum(DOW_TRAFFIC[dow_idx(d)] * event_mult(store_id, d) for d in days) / base


KESTREL_DELAY_WEEKS = {29: 0.40, 30: 0.10, 31: 0.05, 32: 0.15}  # DC fill rate on Kestrel receipts
KESTREL_CATCHUP_WEEK = 33

# --------------------------------------------------------------------------------------
# 1) Expected demand + inventory simulation -> fact_sales_weekly, fact_inventory_weekly
# --------------------------------------------------------------------------------------
sales_rows, inv_rows = [], []
expected_week_sales: dict[tuple[str, int], float] = {}   # store, week -> expected net $ (for plan & traffic)
expected_week_gm: dict[tuple[str, int], list[float]] = {}

for s in STORES:
    week_shock = {w: float(rng.lognormal(0, 0.045)) for w in WEEKS}
    for _, p in products.iterrows():
        cat = p.category
        aff = s.affinity.get(cat, 1.0)

        def expected_units(w: int) -> float:
            lift = PROMOS.get((cat, w), (0, 1.0))[1]
            return p.ref_units * s.scale * aff * SEASON[p.season][w - 27] * lift * week_event_factor(s.store_id, w)

        target_wos = 3.5 if p.theft_risk_tier == "Standard" else 3.0
        if s.store_id == "S101" and p.brand == "Kestrel":
            target_wos = 2.0  # flagship ran lean on Kestrel going into the quarter
        on_hand = int(round(expected_units(27) * target_wos * rng.uniform(0.9, 1.15)))
        pipeline: dict[int, int] = {27: int(round(expected_units(27) * rng.uniform(0.6, 1.0)))}
        delayed_backlog = 0

        for w in WEEKS:
            i = w - 27
            disc_promo, _ = PROMOS.get((cat, w), (0.0, 1.0))
            disc_rate = max(BASE_DISC[cat], disc_promo) + rng.normal(0, 0.004)
            if s.store_id == "S101" and cat in ("Footwear", "Electronics") and 33 <= w <= 36:
                disc_rate += 0.075  # post-OOS service-recovery / price-match discounting (unplanned)
            disc_rate = float(np.clip(disc_rate, 0.01, 0.35))
            exp_u = expected_units(w)

            # Receipts (with Kestrel vendor delay at the DC)
            scheduled = pipeline.pop(w, 0)
            if p.brand == "Kestrel" and w in KESTREL_DELAY_WEEKS:
                received = int(round(scheduled * KESTREL_DELAY_WEEKS[w]))
                delayed_backlog += scheduled - received
            elif p.brand == "Kestrel" and w == KESTREL_CATCHUP_WEEK:
                received = scheduled + delayed_backlog
                delayed_backlog = 0
            else:
                received = scheduled

            begin = on_hand
            available = begin + received
            demand = int(rng.poisson(exp_u * week_shock[w]))

            if demand >= available and demand > 0:
                sold = available
                frac_missing = 1 - (available / demand) if demand else 1
                oos_days = 7 if available == 0 else int(np.clip(round(7 * frac_missing * 1.4 + rng.uniform(0, 1)), 1, 7))
            else:
                sold = demand
                oos_days = 0
                if rng.random() < s.phantom_oos_p:           # on-shelf execution gaps
                    oos_days += int(rng.integers(1, 4))
                if available - sold < 0.35 * exp_u:          # ran thin late in week
                    oos_days += int(rng.integers(1, 3))
                oos_days = min(oos_days, 7)

            returned = int(rng.binomial(sold, RETURN_RATE[cat])) if sold else 0
            theft_mult = 2.4 if p.theft_risk_tier == "High" else 1.0
            if s.store_id == "S104" and p.theft_risk_tier == "High":
                theft_mult = 3.2
            shrink = int(rng.poisson(sold * s.shrink_rate * theft_mult)) if sold else 0
            shrink = min(shrink, available - sold + returned)
            end = available - sold + returned - shrink

            # Replenishment (order at week end, arrives next week)
            next_exp = expected_units(min(w + 1, 39))
            wos = target_wos
            if cat == "Camping" and w >= 36:
                wos = 1.8  # wind down seasonal camping
            in_transit = sum(pipeline.values()) + (delayed_backlog if p.brand == "Kestrel" else 0)
            if end + in_transit < 2.0 * next_exp and w < 39:
                qty = max(0, wos * next_exp - end - in_transit)
                cp = int(p.case_pack)
                qty = int(math.ceil(qty / cp) * cp)
                if qty:
                    pipeline[w + 1] = pipeline.get(w + 1, 0) + qty
            on_order = sum(pipeline.values()) + (delayed_backlog if p.brand == "Kestrel" else 0)
            on_hand = end

            gross = round(sold * p.list_price, 2)
            discount = round(gross * disc_rate, 2)
            ret_amt = round(returned * p.list_price * (1 - disc_rate), 2)
            net = round(gross - discount - ret_amt, 2)
            cogs = round((sold - returned) * p.unit_cost, 2)

            # expected (planning view: no noise, no supply issues)
            exp_net = exp_u * p.list_price * (1 - max(BASE_DISC[cat], disc_promo)) * (1 - RETURN_RATE[cat])
            exp_cogs = exp_u * (1 - RETURN_RATE[cat]) * p.unit_cost
            expected_week_sales[(s.store_id, w)] = expected_week_sales.get((s.store_id, w), 0) + exp_net
            g = expected_week_gm.setdefault((s.store_id, w), [0.0, 0.0])
            g[0] += exp_net
            g[1] += exp_cogs

            ws, we = week_start(w), week_start(w) + timedelta(days=6)
            sales_rows.append(dict(store_id=s.store_id, sku=p.sku, fiscal_year=2026, fiscal_week=w,
                                   week_start_date=ws, week_end_date=we, units_sold=sold,
                                   units_returned=returned, gross_sales=gross, discount_amount=discount,
                                   return_amount=ret_amt, net_sales=net, cogs=cogs,
                                   promo_name=PROMO_NAME.get(w) if (cat, w) in PROMOS else None))
            inv_rows.append(dict(store_id=s.store_id, sku=p.sku, fiscal_year=2026, fiscal_week=w,
                                 week_start_date=ws, week_end_date=we, begin_on_hand_units=begin,
                                 units_received=received, units_sold=sold,
                                 units_returned_to_stock=returned, shrink_units=shrink,
                                 shrink_retail_value=round(shrink * p.list_price, 2),
                                 end_on_hand_units=end, on_order_units=on_order,
                                 days_out_of_stock=oos_days))

fact_sales_weekly = pd.DataFrame(sales_rows)
fact_inventory_weekly = pd.DataFrame(inv_rows)

# --------------------------------------------------------------------------------------
# 2) Daily store operations: traffic, transactions, sales split, labor
# --------------------------------------------------------------------------------------
wk = fact_sales_weekly.groupby(["store_id", "fiscal_week"])[
    ["units_sold", "units_returned", "gross_sales", "discount_amount", "return_amount", "net_sales"]].sum()


def largest_remainder(total: int, weights: np.ndarray) -> np.ndarray:
    raw = weights / weights.sum() * total
    base = np.floor(raw).astype(int)
    rem = total - base.sum()
    if rem > 0:
        base[np.argsort(-(raw - base))[:rem]] += 1
    return base


def split_money(total: float, weights: np.ndarray) -> np.ndarray:
    vals = np.round(weights / weights.sum() * total, 2)
    vals[-1] = round(total - vals[:-1].sum(), 2)
    return vals


daily_rows = []
for s in STORES:
    for w in WEEKS:
        days = [week_start(w) + timedelta(days=i) for i in range(7)]
        exp_sales = expected_week_sales[(s.store_id, w)]
        act = wk.loc[(s.store_id, w)]
        dow_w = np.array([DOW_TRAFFIC[dow_idx(d)] * event_mult(s.store_id, d) for d in days])
        share = dow_w / dow_w.sum()

        # Traffic: calibrated to expected sales; promo weeks pull extra traffic but convert better
        promo_week = w in (31, 32, 37, 38, 39)
        traffic = np.round(exp_sales * share / (s.conv_target * s.atv_target)
                           * (0.95 if promo_week else 1.0)
                           * rng.lognormal(0, 0.055, 7)).astype(int)

        # Conversion responds to lost sales (OOS) and promos
        perf = act.net_sales / exp_sales
        conv = s.conv_target * (perf ** 0.7) * (1.04 if promo_week else 1.0) * rng.lognormal(0, 0.035, 7)
        conv = np.clip(conv, 0.08, 0.45)
        txns = np.maximum(1, np.round(traffic * conv)).astype(int)

        # Daily sales split follows realized transactions with basket-size noise
        sales_w = txns * rng.lognormal(0, 0.05, 7)
        net = split_money(act.net_sales, sales_w)
        gross = split_money(act.gross_sales, sales_w)
        disc = split_money(act.discount_amount, sales_w)
        ret = split_money(act.return_amount, sales_w)
        units = largest_remainder(int(act.units_sold), sales_w)
        units_ret = largest_remainder(int(act.units_returned), sales_w)

        # Labor: standard hours from expected sales; 40% fixed coverage, 60% traffic-driven
        std_week_hours = s.labor_pct_std * exp_sales / s.wage
        exp_share = share
        std_hours = std_week_hours * (0.40 / 7 + 0.60 * exp_share)
        sched = std_hours.copy()
        if s.store_id == "S103" and w <= 33:  # over-scheduled weekdays until correction
            for j, d in enumerate(days):
                sched[j] *= 1.28 if dow_idx(d) in (1, 2, 3, 4) else 1.10
        actual = sched * rng.lognormal(0, 0.03, 7)
        for j, d in enumerate(days):
            if s.store_id == "S103" and d == date(2026, 9, 22):
                actual[j] = sched[j] * 0.62  # sent team home during outage
        wage = s.wage * (1.065 if (s.store_id == "S104" and w >= 34) else 1.0)  # overtime premium
        sched = np.round(sched * 4) / 4
        actual = np.round(actual * 4) / 4
        cost = np.round(actual * wage * rng.lognormal(0, 0.008, 7), 2)

        for j, d in enumerate(days):
            daily_rows.append(dict(
                store_id=s.store_id, business_date=d, fiscal_year=2026, fiscal_quarter=3,
                fiscal_month=FISCAL_MONTH[w], fiscal_week=w, day_of_week=DOW_NAMES[dow_idx(d)],
                foot_traffic=int(traffic[j]), transaction_count=int(txns[j]),
                units_sold=int(units[j]), units_returned=int(units_ret[j]),
                gross_sales=float(gross[j]), discount_amount=float(disc[j]),
                return_amount=float(ret[j]), net_sales=float(net[j]),
                scheduled_labor_hours=float(sched[j]), actual_labor_hours=float(actual[j]),
                labor_cost=float(cost[j])))

fact_store_daily = pd.DataFrame(daily_rows)

# --------------------------------------------------------------------------------------
# 3) Plan (from the planning system: built on expected demand x store bias)
# --------------------------------------------------------------------------------------
plan_rows = []
for s in STORES:
    for w in WEEKS:
        exp_sales = expected_week_sales[(s.store_id, w)]
        rev, cg = expected_week_gm[(s.store_id, w)]
        hours = s.labor_pct_std * exp_sales / s.wage
        plan_sales = round(exp_sales * s.plan_bias * rng.lognormal(0, 0.012) / 100) * 100
        plan_rows.append(dict(
            store_id=s.store_id, fiscal_year=2026, fiscal_week=w,
            week_start_date=week_start(w), week_end_date=week_start(w) + timedelta(days=6),
            net_sales_plan=float(plan_sales),
            gross_margin_pct_plan=round((rev - cg) / rev * 100 + 0.3, 1),
            labor_hours_budget=round(hours * s.plan_bias, 1),
            labor_cost_budget=round(hours * s.plan_bias * s.wage, 2),
            transactions_plan=int(round(plan_sales / s.atv_target)),
        ))
fact_sales_plan = pd.DataFrame(plan_rows)

# --------------------------------------------------------------------------------------
# 4) Dimensions: store, product, employee
# --------------------------------------------------------------------------------------
FIRST = ["James", "Maria", "Kevin", "Aisha", "Tyler", "Mei", "Jordan", "Sofia", "Ethan", "Fatima",
         "Noah", "Hannah", "Diego", "Grace", "Liam", "Nia", "Owen", "Chloe", "Mateo", "Leah",
         "Isaac", "Amara", "Caleb", "Zoe", "Ryan", "Keiko", "Marcus", "Elena", "Andre", "Riley",
         "Samuel", "Jasmine", "Lucas", "Anika", "Cole", "Tessa", "Hiro", "Brianna", "Miles", "Talia",
         "Wyatt", "Lena", "Gabriel", "Rosa", "Eli", "Naomi", "Dylan", "Ivy", "Jamal", "Paige",
         "Connor", "Yara", "Aaron", "Maya", "Felix", "Carmen", "Logan", "Sana", "Adrian", "Quinn",
         "Trevor", "Lucia", "Devin", "Harper", "Omar", "Skye", "Blake", "Ines", "Reid", "June"]
LAST = ["Nguyen", "Johnson", "Patel", "Garcia", "Kim", "Thompson", "Okafor", "Martinez", "Larsen",
        "Brooks", "Hernandez", "Yamamoto", "Wright", "Ali", "Peterson", "Lopez", "Chen", "Foster",
        "Reyes", "Sullivan", "Morgan", "Hassan", "Bennett", "Cruz", "Olsen", "Park", "Rivera",
        "Hughes", "Singh", "Flores", "Carter", "Tanaka", "Bailey", "Ramos", "Ward", "Sato", "Price",
        "Castillo", "Jensen", "Murphy", "Diaz", "Lindqvist", "Coleman", "Mendoza", "Grant", "Ortiz"]

DM = dict(first="Laura", last="Mitchell")
SM = {"S101": ("Daniel", "Okafor"), "S102": ("Marcus", "Bell"),
      "S103": ("Priya", "Raman"), "S104": ("Sofia", "Alvarez")}
HEADCOUNT = {"S101": 22, "S102": 18, "S103": 14, "S104": 13}
TERMS = {"S101": 2, "S102": 1, "S103": 2, "S104": 3}
REHIRES = {"S101": 2, "S102": 1, "S103": 1, "S104": 2}
TERM_REASONS = ["Voluntary - Better Pay", "Voluntary - Schedule Conflict", "Voluntary - Relocation",
                "Voluntary - Returned to School", "Involuntary - Attendance",
                "Involuntary - Policy Violation", "Voluntary - Job Abandonment"]
BASE_RATE = {"S101": 21.30, "S102": 18.50, "S103": 17.60, "S104": 17.60}  # local min-wage aware

emp_rows = []
used_names: set[tuple[str, str]] = {(DM["first"], DM["last"])} | set(SM.values())
eid = iter(range(10001, 99999))


def new_name() -> tuple[str, str]:
    while True:
        n = (str(rng.choice(FIRST)), str(rng.choice(LAST)))
        if n not in used_names:
            used_names.add(n)
            return n


def rand_date(a: date, b: date) -> date:
    return a + timedelta(days=int(rng.integers(0, (b - a).days + 1)))


q_start, q_end = DAYS[0], DAYS[-1]
dm_id = f"E{next(eid)}"
emp_rows.append(dict(employee_id=dm_id, store_id=None, district_id="D10", first_name=DM["first"],
                     last_name=DM["last"], job_title="District Manager", employment_type="Full-Time",
                     pay_type="Salary", hourly_rate=None, hire_date=date(2012, 6, 4),
                     termination_date=None, termination_reason=None, manager_employee_id=None))
sm_ids = {}
for s in STORES:
    f, l = SM[s.store_id]
    sm_ids[s.store_id] = f"E{next(eid)}"
    hd = {"S101": date(2016, 3, 14), "S102": date(2017, 7, 10), "S103": date(2021, 1, 11),
          "S104": date(2024, 1, 8)}[s.store_id]
    emp_rows.append(dict(employee_id=sm_ids[s.store_id], store_id=s.store_id, district_id="D10",
                         first_name=f, last_name=l, job_title="Store Manager",
                         employment_type="Full-Time", pay_type="Salary", hourly_rate=None,
                         hire_date=hd, termination_date=None, termination_reason=None,
                         manager_employee_id=dm_id))

for s in STORES:
    earliest = max(s.open_date - timedelta(days=60), date(2013, 1, 1))
    roles = (["Assistant Store Manager"] * (2 if s.store_id == "S101" else 1)
             + ["Department Lead"] * (3 if s.store_id in ("S101", "S102") else 2)
             + ["Inventory Specialist"] * (2 if s.store_id == "S101" else 1))
    roles += ["Sales Associate"] * (HEADCOUNT[s.store_id] - 1 - len(roles))
    store_emps = []
    for r in roles:
        f, l = new_name()
        if r == "Sales Associate":
            hd = rand_date(max(earliest, date(2022, 1, 1)), date(2026, 7, 15))
            et = "Part-Time" if rng.random() < 0.55 else "Full-Time"
            rate = BASE_RATE[s.store_id] + rng.uniform(0, 3.0)
        elif r == "Inventory Specialist":
            hd, et, rate = rand_date(earliest, date(2025, 12, 31)), "Full-Time", BASE_RATE[s.store_id] + rng.uniform(2, 4)
        elif r == "Department Lead":
            hd, et, rate = rand_date(earliest, date(2025, 6, 30)), "Full-Time", BASE_RATE[s.store_id] + rng.uniform(4, 6.5)
        else:
            hd, et, rate = rand_date(earliest, date(2024, 12, 31)), "Full-Time", BASE_RATE[s.store_id] + rng.uniform(7, 10)
        row = dict(employee_id=f"E{next(eid)}", store_id=s.store_id, district_id="D10", first_name=f,
                   last_name=l, job_title=r, employment_type=et, pay_type="Hourly",
                   hourly_rate=round(rate, 2), hire_date=hd, termination_date=None,
                   termination_reason=None, manager_employee_id=sm_ids[s.store_id])
        store_emps.append(row)
    # Terminations during the quarter: mostly associates
    assoc = [e for e in store_emps if e["job_title"] == "Sales Associate"]
    term_idx = rng.choice(len(assoc), size=TERMS[s.store_id], replace=False)
    termed = []
    for k in term_idx:
        td = rand_date(q_start + timedelta(days=5), q_end - timedelta(days=10))
        assoc[k]["termination_date"] = td
        assoc[k]["termination_reason"] = str(rng.choice(TERM_REASONS, p=[.26, .22, .1, .14, .14, .06, .08]))
        termed.append(td)
    if s.store_id == "S104":  # one department lead also left -> leadership gap
        lead = next(e for e in store_emps if e["job_title"] == "Department Lead")
        lead["termination_date"], lead["termination_reason"] = date(2026, 9, 18), "Voluntary - Better Pay"
        termed.append(lead["termination_date"])
    # Replacement hires (S104 can't backfill all -> open positions)
    for td in sorted(termed)[: REHIRES[s.store_id]]:
        f, l = new_name()
        hd = td + timedelta(days=int(rng.integers(12, 30)))
        if hd > q_end:
            continue
        store_emps.append(dict(employee_id=f"E{next(eid)}", store_id=s.store_id, district_id="D10",
                               first_name=f, last_name=l, job_title="Sales Associate",
                               employment_type="Part-Time", pay_type="Hourly",
                               hourly_rate=round(BASE_RATE[s.store_id] + rng.uniform(0, 1.0), 2),
                               hire_date=hd, termination_date=None, termination_reason=None,
                               manager_employee_id=sm_ids[s.store_id]))
    emp_rows.extend(store_emps)

dim_employee = pd.DataFrame(emp_rows)

dim_store = pd.DataFrame([dict(
    store_id=s.store_id, store_name=s.store_name, store_format=s.store_format,
    district_id="D10", district_name="Puget Sound", region_id="R03", region_name="Pacific Northwest",
    city=s.city, state="WA", postal_code=s.postal_code, sq_footage=s.sq_footage,
    open_date=s.open_date, operating_hours=s.operating_hours,
    store_manager_employee_id=sm_ids[s.store_id], district_manager_employee_id=dm_id,
    store_status="Open") for s in STORES])

dim_product = products.drop(columns=["ref_units", "season", "case_pack"]).assign(
    case_pack_qty=products.case_pack,
    seasonality=products.season.map({"core": "Year-Round", "school": "Back-to-School",
                                     "summer": "Spring/Summer", "winter": "Fall/Winter",
                                     "rain": "Fall/Winter", "camping": "Spring/Summer",
                                     "dark": "Year-Round"}),
    product_status="Active")

# --------------------------------------------------------------------------------------
# 5) Security: user -> store access (for row-level security later)
# --------------------------------------------------------------------------------------
users = [("u_sm_s101", "daniel.okafor", "Daniel Okafor", "store_manager", sm_ids["S101"], ["S101"]),
         ("u_sm_s103", "priya.raman", "Priya Raman", "store_manager", sm_ids["S103"], ["S103"]),
         ("u_dm_d10", "laura.mitchell", "Laura Mitchell", "district_manager", dm_id,
          [s.store_id for s in STORES])]
user_access = pd.DataFrame([dict(user_id=u, username=un, display_name=dn,
                                 email=f"{un}@cascaderidge.example", persona=pers,
                                 employee_id=e, district_id="D10", store_id=st,
                                 access_level="STORE" if pers == "store_manager" else "DISTRICT")
                            for u, un, dn, pers, e, stores in users for st in stores])

# --------------------------------------------------------------------------------------
# Write
# --------------------------------------------------------------------------------------
OUT.mkdir(parents=True, exist_ok=True)
SEC.mkdir(parents=True, exist_ok=True)
tables = {"dim_store": dim_store, "dim_product": dim_product, "dim_employee": dim_employee,
          "fact_store_daily": fact_store_daily, "fact_sales_weekly": fact_sales_weekly,
          "fact_inventory_weekly": fact_inventory_weekly, "fact_sales_plan": fact_sales_plan}
total = 0
for name, df in tables.items():
    df.to_csv(OUT / f"{name}.csv", index=False)
    total += len(df)
    print(f"  {name:<24} {len(df):>6,} rows")
user_access.to_csv(SEC / "user_access.csv", index=False)
print(f"  {'security.user_access':<24} {len(user_access):>6,} rows")
print(f"  {'TOTAL (data tables)':<24} {total:>6,} rows")
