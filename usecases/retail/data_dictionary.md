# Data Dictionary — Silver Layer

**Company:** Cascade Ridge Outfitters (fictional specialty outdoor retailer)
**Scope:** District D10 "Puget Sound", 4 stores, FY2026 Q3 (fiscal weeks 27–39, 2026-08-02 → 2026-10-31)
**Calendar:** NRF 4-5-4. Weeks run Sunday–Saturday. August = wk 27–30, September = wk 31–35, October = wk 36–39.
**Layer:** Silver (cleaned, conformed, typed, keys enforced). No derived KPIs are stored; they are
defined once in [`kpis/kpi_catalog.yaml`](kpis/kpi_catalog.yaml).

## Entity-Relationship Model

```mermaid
erDiagram
    dim_store ||--o{ fact_store_daily       : "store_id"
    dim_store ||--o{ fact_sales_weekly      : "store_id"
    dim_store ||--o{ fact_inventory_weekly  : "store_id"
    dim_store ||--o{ fact_sales_plan        : "store_id"
    dim_store ||--o{ dim_employee           : "store_id"
    dim_product ||--o{ fact_sales_weekly    : "sku"
    dim_product ||--o{ fact_inventory_weekly: "sku"
    dim_employee ||--o| dim_store           : "store_manager_employee_id"
    dim_employee ||--o{ user_access         : "employee_id"
    dim_store ||--o{ user_access            : "store_id (RLS)"
    fact_sales_weekly ||--|| fact_inventory_weekly : "store_id, sku, fiscal_week"
    fact_store_daily }o--|| fact_sales_plan : "store_id, fiscal_week"
```

| Table | Grain | Rows | Source system (simulated) |
|---|---|---:|---|
| `dim_store` | 1 row per store | 4 | Store master (ERP) |
| `dim_product` | 1 row per SKU | 40 | Product master (PIM) |
| `dim_employee` | 1 row per employee (active at any point in Q3) | 74 | HRIS |
| `fact_store_daily` | store × business_date | 364 | POS daily flash + door counters + time & attendance |
| `fact_sales_weekly` | store × SKU × fiscal_week | 2,080 | POS item sales |
| `fact_inventory_weekly` | store × SKU × fiscal_week | 2,080 | Store inventory system / cycle counts |
| `fact_sales_plan` | store × fiscal_week | 52 | Financial planning (FP&A) |
| `security.user_access` | user × accessible store | 6 | IAM / entitlement mapping (for RLS) |
| **Total** | | **~4.7k** | |

### Reconciliation guarantees
These are checked by `scripts/validate_data.py`.
- Σ `fact_store_daily.net_sales` = Σ `fact_sales_weekly.net_sales`, to the cent, for each store-week. The same holds for units, gross sales, discounts and returns.
- `fact_sales_weekly.units_sold` = `fact_inventory_weekly.units_sold` for every store-SKU-week.
- Inventory roll-forward: `end = begin + received − sold + returned_to_stock − shrink`, and `end(wk n) = begin(wk n+1)`.
- `net_sales = gross_sales − discount_amount − return_amount`.

---

## dim_store
| Column | Type | Description |
|---|---|---|
| `store_id` **PK** | varchar | Store code (S101–S104). |
| `store_name` | varchar | Display name. |
| `store_format` | varchar | `Flagship`, `Suburban`, `Mall`, `Power Center`. Drives structural KPI differences such as conversion. |
| `district_id`, `district_name` | varchar | `D10`, `Puget Sound`. |
| `region_id`, `region_name` | varchar | `R03`, `Pacific Northwest`. |
| `city`, `state`, `postal_code` | varchar | Location. |
| `sq_footage` | int | Selling + backroom square feet. |
| `open_date` | date | Store opening date. S104 opened in 2024 and is the "new store". |
| `operating_hours` | varchar | Standard daily hours. |
| `store_manager_employee_id` **FK** | varchar | → `dim_employee.employee_id`. |
| `district_manager_employee_id` **FK** | varchar | → `dim_employee.employee_id`. |
| `store_status` | varchar | `Open`. |

## dim_product
| Column | Type | Description |
|---|---|---|
| `sku` **PK** | varchar | e.g. `FW-1001`. Prefix = category. |
| `product_name` | varchar | Full product name. |
| `category` | varchar | Footwear, Outerwear, Apparel, Camping, Packs & Hydration, Electronics, Accessories. |
| `subcategory` | varchar | e.g. Hiking Boots, Rain Shells, Tents. |
| `brand` | varchar | Ridgeline (private label), Kestrel, AlpenTrek, Basecamp Co., TrailTech, etc. |
| `vendor_name` | varchar | Supplier. *Kestrel Brands Inc.* had a delivery disruption in Q3. |
| `unit_cost` | decimal | Landed cost per unit (USD). |
| `list_price` | decimal | Regular retail price (USD). |
| `theft_risk_tier` | varchar | `High` / `Standard`. High-tier SKUs follow LP controls (SOP-DM-002). |
| `case_pack_qty` | int | Replenishment order multiple. |
| `seasonality` | varchar | Year-Round, Back-to-School, Spring/Summer, Fall/Winter. |
| `product_status` | varchar | `Active`. |

## dim_employee
| Column | Type | Description |
|---|---|---|
| `employee_id` **PK** | varchar | e.g. `E10002`. |
| `store_id` **FK** | varchar | Home store. NULL for district staff. |
| `district_id` | varchar | `D10`. |
| `first_name`, `last_name` | varchar | Fictional names. |
| `job_title` | varchar | District Manager, Store Manager, Assistant Store Manager, Department Lead, Inventory Specialist, Sales Associate. |
| `employment_type` | varchar | `Full-Time` / `Part-Time`. |
| `pay_type` | varchar | `Salary` / `Hourly`. |
| `hourly_rate` | decimal | Base hourly rate. NULL for salaried staff. |
| `hire_date` | date | |
| `termination_date` | date | NULL if active. |
| `termination_reason` | varchar | Voluntary / Involuntary reason code. |
| `manager_employee_id` **FK** | varchar | Reports-to (self-join). |

## fact_store_daily
| Column | Type | Description |
|---|---|---|
| `store_id` **PK, FK** | varchar | |
| `business_date` **PK** | date | |
| `fiscal_year`, `fiscal_quarter`, `fiscal_month`, `fiscal_week` | int / varchar | 4-5-4 calendar attributes. |
| `day_of_week` | varchar | Sunday … Saturday. |
| `foot_traffic` | int | Door-counter visitors (entries). |
| `transaction_count` | int | Completed POS sales transactions. |
| `units_sold` | int | Gross units sold. |
| `units_returned` | int | Units returned. |
| `gross_sales` | decimal | Units × list price. |
| `discount_amount` | decimal | All discounts: promo, price match, service recovery, loyalty. |
| `return_amount` | decimal | Refund value of returns. |
| `net_sales` | decimal | gross − discount − returns. **The sales figure used for all KPIs.** |
| `scheduled_labor_hours` | decimal | Hourly labor hours on the posted schedule. |
| `actual_labor_hours` | decimal | Hourly labor hours worked (time & attendance). |
| `labor_cost` | decimal | Hourly labor cost incl. overtime premium and payroll burden. |

## fact_sales_weekly
| Column | Type | Description |
|---|---|---|
| `store_id`, `sku`, `fiscal_week` **PK** | | |
| `fiscal_year`, `week_start_date`, `week_end_date` | | |
| `units_sold`, `units_returned` | int | |
| `gross_sales`, `discount_amount`, `return_amount`, `net_sales` | decimal | Same definitions as the daily table. |
| `cogs` | decimal | Cost of goods sold for net units (sold − returned) × unit cost. |
| `promo_name` | varchar | Planned promotion active for this SKU's category that week, else NULL. |

## fact_inventory_weekly
| Column | Type | Description |
|---|---|---|
| `store_id`, `sku`, `fiscal_week` **PK** | | |
| `fiscal_year`, `week_start_date`, `week_end_date` | | |
| `begin_on_hand_units` | int | On hand at the start of the week. |
| `units_received` | int | Receipts from the DC. |
| `units_sold` | int | Equals `fact_sales_weekly.units_sold`. |
| `units_returned_to_stock` | int | Customer returns put back into sellable stock. |
| `shrink_units` | int | Negative adjustments (theft, damage, admin error). |
| `shrink_retail_value` | decimal | shrink_units × list price. |
| `end_on_hand_units` | int | On hand at the end of the week. |
| `on_order_units` | int | Units ordered but not yet received at week end, including vendor-delayed backlog. |
| `days_out_of_stock` | int (0–7) | Days in the week with no sellable unit on the floor (true OOS + on-shelf gaps). |

## fact_sales_plan
| Column | Type | Description |
|---|---|---|
| `store_id`, `fiscal_week` **PK** | | |
| `fiscal_year`, `week_start_date`, `week_end_date` | | |
| `net_sales_plan` | decimal | Weekly net sales plan (USD). Includes planned promotions. |
| `gross_margin_pct_plan` | decimal | Planned merchandise margin %. |
| `labor_hours_budget` | decimal | Budgeted hourly labor hours. |
| `labor_cost_budget` | decimal | Budgeted hourly labor cost. |
| `transactions_plan` | int | Planned transaction count. |

## security.user_access (RLS mapping)
| Column | Type | Description |
|---|---|---|
| `user_id` | varchar | App user id. |
| `username`, `display_name`, `email` | varchar | Fictional identity (`.example` domain). |
| `persona` | varchar | `store_manager` / `district_manager`. |
| `employee_id` **FK** | varchar | → `dim_employee`. |
| `district_id` | varchar | |
| `store_id` | varchar | One row per store the user may see. |
| `access_level` | varchar | `STORE` / `DISTRICT`. |

**Demo users**
| User | Persona | Sees |
|---|---|---|
| `daniel.okafor` | Store Manager | S101 Seattle Downtown Flagship |
| `priya.raman` | Store Manager | S103 Tacoma Mall |
| `laura.mitchell` | District Manager | S101, S102, S103, S104 |

RLS predicate later: `store_id IN (SELECT store_id FROM security.user_access WHERE user_id = current_user)`.
It applies to every fact table and to `dim_store` / `dim_employee`. `dim_product` is not restricted.
