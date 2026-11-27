# Retail Insights Copilot

A persona-aware chat assistant for retail field leaders. Store managers and district managers
ask questions in plain language about their **structured operational data** (sales, traffic,
inventory, labor, plan) and the **org standards** in their SOPs, and get grounded insights with
conversation history.

> **Status: Phase 0 — data foundation.** This repo currently contains only the synthetic
> dataset, KPI catalog and SOPs. Solution design (retrieval, text-to-SQL, RLS, chat UI) comes next.

## Business Scenario
**Cascade Ridge Outfitters** is a fictional specialty outdoor retailer. The data covers the
**Puget Sound district (D10)**: 4 stores in FY2026 Q3 (2026-08-02 → 2026-10-31, NRF 4-5-4 weeks 27–39).

| Persona | User | Scope | KPIs |
|---|---|---|---|
| Store Manager | Daniel Okafor | S101 Seattle Downtown Flagship | Net Sales vs Plan · Conversion · ATV (+UPT) · Out-of-Stock Rate · Sales per Labor Hour |
| Store Manager | Priya Raman | S103 Tacoma Mall | (same) |
| District Manager | Laura Mitchell | All 4 stores | District Sales vs Plan · Gross Margin vs Plan · Shrink % · Labor Cost % · Turnover |

### Storylines embedded in the data
These give the assistant something real to find.

| Store | What happened | Where it shows up |
|---|---|---|
| **S101** Seattle Flagship | The Kestrel footwear vendor delay (wk 29–32) hit the flagship hardest because it was running lean. Then came unplanned price-match and service-recovery discounting on Footwear & Electronics (wk 33–36). | OOS spikes, conversion dip, sales below plan, then margin below plan and a high discount rate |
| **S102** Bellevue | Healthy store. Beats plan, strong camping and electronics, low shrink. | Benchmark / best practice |
| **S103** Tacoma Mall | Low conversion due to mall browsing traffic. Over-scheduled weekdays in wk 27–33, corrected from wk 34. Power outage on 2026-09-22. | SPLH and labor % red, then they recover |
| **S104** Everett | Newer store. High shrink on high-theft SKUs, high turnover (including a Department Lead), overtime from open positions, and an aggressive plan it misses. | Shrink 3.4%, turnover above 130%, sales vs plan about 94% |
| District | Labor Day camping sale, Fall Gear Up promo, camping clearance, October rain season (outerwear), atmospheric-river weekend 2026-10-24/25. | Seasonality, promo margin dilution, traffic dips |

## Repository Layout
```
retail-insights-copilot/
├── data/
│   ├── data_dictionary.md          # ERD, grains, columns, reconciliation rules, RLS model
│   ├── structured/                 # silver-layer tables (CSV)
│   │   ├── dim_store.csv  dim_product.csv  dim_employee.csv
│   │   ├── fact_store_daily.csv  fact_sales_weekly.csv
│   │   └── fact_inventory_weekly.csv  fact_sales_plan.csv
│   ├── security/user_access.csv    # user → store entitlements (RLS)
│   ├── kpis/kpi_catalog.yaml       # 10 governed KPI definitions with SQL + thresholds
│   └── sops/
│       ├── store_manager/          # SOP-SM-001 Inventory & OOS · SOP-SM-002 Labor & Productivity
│       └── district_manager/       # SOP-DM-001 WBR & Performance · SOP-DM-002 Shrink & Margin
├── scripts/
│   ├── generate_data.py            # deterministic generator (seeded)
│   └── validate_data.py            # integrity checks + KPI scorecard from the catalog
└── src/retail_insights_copilot/    # application code (next phase)
```

## Quick Start
```bash
uv sync
uv run python scripts/generate_data.py                         # regenerate data (deterministic)
uv run python scripts/validate_data.py                         # checks + full-quarter scorecard
uv run python scripts/validate_data.py 2026-08-23 2026-09-12   # scorecard for any date range
```
