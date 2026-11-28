# tenant.fact_sales_weekly

## Description

POS item sales, one row per store per SKU per fiscal week. Use for category/product/margin analysis. Gross margin % = (net_sales - cogs) / net_sales.

## Columns

| Name            | Type          | Default | Nullable | Children | Parents                                     | Comment                                                                                                                        |
| --------------- | ------------- | ------- | -------- | -------- | ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| store_id        | varchar(8)    |         | false    |          | [tenant.dim_store](tenant.dim_store.md)     |                                                                                                                                |
| sku             | varchar(12)   |         | false    |          | [tenant.dim_product](tenant.dim_product.md) |                                                                                                                                |
| fiscal_year     | smallint      |         | false    |          |                                             |                                                                                                                                |
| fiscal_week     | smallint      |         | false    |          |                                             |                                                                                                                                |
| week_start_date | date          |         | false    |          |                                             |                                                                                                                                |
| week_end_date   | date          |         | false    |          |                                             |                                                                                                                                |
| units_sold      | integer       |         | false    |          |                                             |                                                                                                                                |
| units_returned  | integer       |         | false    |          |                                             |                                                                                                                                |
| gross_sales     | numeric(12,2) |         | false    |          |                                             |                                                                                                                                |
| discount_amount | numeric(12,2) |         | false    |          |                                             |                                                                                                                                |
| return_amount   | numeric(12,2) |         | false    |          |                                             |                                                                                                                                |
| net_sales       | numeric(12,2) |         | false    |          |                                             |                                                                                                                                |
| cogs            | numeric(12,2) |         | false    |          |                                             | Cost of goods sold for net units (units_sold - units_returned) x unit_cost, USD.                                               |
| promo_name      | varchar(60)   |         | true     |          |                                             | Planned promotion active for this SKU category that week (Labor Day Camping Sale, Fall Gear Up, Camping Clearance), else NULL. |

## Constraints

| Name                                   | Type        | Definition                                                   |
| -------------------------------------- | ----------- | ------------------------------------------------------------ |
| fact_sales_weekly_check                | CHECK       | CHECK ((week_end_date = (week_start_date + 6)))              |
| fact_sales_weekly_fiscal_week_check    | CHECK       | CHECK (((fiscal_week >= 1) AND (fiscal_week <= 53)))         |
| fact_sales_weekly_units_returned_check | CHECK       | CHECK ((units_returned >= 0))                                |
| fact_sales_weekly_units_sold_check     | CHECK       | CHECK ((units_sold >= 0))                                    |
| fact_sales_weekly_store_id_fkey        | FOREIGN KEY | FOREIGN KEY (store_id) REFERENCES tenant.dim_store(store_id) |
| fact_sales_weekly_sku_fkey             | FOREIGN KEY | FOREIGN KEY (sku) REFERENCES tenant.dim_product(sku)         |
| fact_sales_weekly_pkey                 | PRIMARY KEY | PRIMARY KEY (store_id, sku, fiscal_week)                     |

## Indexes

| Name                   | Definition                                                                                                      |
| ---------------------- | --------------------------------------------------------------------------------------------------------------- |
| fact_sales_weekly_pkey | CREATE UNIQUE INDEX fact_sales_weekly_pkey ON tenant.fact_sales_weekly USING btree (store_id, sku, fiscal_week) |
| ix_sales_weekly_sku    | CREATE INDEX ix_sales_weekly_sku ON tenant.fact_sales_weekly USING btree (sku)                                  |
| ix_sales_weekly_week   | CREATE INDEX ix_sales_weekly_week ON tenant.fact_sales_weekly USING btree (fiscal_week, store_id)               |

## Relations

![er](tenant.fact_sales_weekly.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
