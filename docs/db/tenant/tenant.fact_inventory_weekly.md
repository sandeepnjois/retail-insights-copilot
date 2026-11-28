# tenant.fact_inventory_weekly

## Description

Store inventory roll-forward per store per SKU per fiscal week, with out-of-stock days and shrink. OOS rate = SUM(days_out_of_stock) / (COUNT(*) * 7).

## Columns

| Name                    | Type          | Default | Nullable | Children | Parents                                     | Comment                                                                              |
| ----------------------- | ------------- | ------- | -------- | -------- | ------------------------------------------- | ------------------------------------------------------------------------------------ |
| store_id                | varchar(8)    |         | false    |          | [tenant.dim_store](tenant.dim_store.md)     |                                                                                      |
| sku                     | varchar(12)   |         | false    |          | [tenant.dim_product](tenant.dim_product.md) |                                                                                      |
| fiscal_year             | smallint      |         | false    |          |                                             |                                                                                      |
| fiscal_week             | smallint      |         | false    |          |                                             |                                                                                      |
| week_start_date         | date          |         | false    |          |                                             |                                                                                      |
| week_end_date           | date          |         | false    |          |                                             |                                                                                      |
| begin_on_hand_units     | integer       |         | false    |          |                                             |                                                                                      |
| units_received          | integer       |         | false    |          |                                             |                                                                                      |
| units_sold              | integer       |         | false    |          |                                             | Equals fact_sales_weekly.units_sold for the same store/sku/week.                     |
| units_returned_to_stock | integer       |         | false    |          |                                             |                                                                                      |
| shrink_units            | integer       |         | false    |          |                                             | Negative inventory adjustments: theft, damage, admin error (cycle counts).           |
| shrink_retail_value     | numeric(12,2) |         | false    |          |                                             | shrink_units x list_price, USD. Shrink % of sales = shrink_retail_value / net_sales. |
| end_on_hand_units       | integer       |         | false    |          |                                             |                                                                                      |
| on_order_units          | integer       |         | false    |          |                                             | Ordered but not yet received at week end, incl. vendor-delayed backlog.              |
| days_out_of_stock       | smallint      |         | false    |          |                                             | Days (0-7) with no sellable unit on the floor: true stock-outs plus on-shelf gaps.   |

## Constraints

| Name                                                | Type        | Definition                                                                                                                       |
| --------------------------------------------------- | ----------- | -------------------------------------------------------------------------------------------------------------------------------- |
| fact_inventory_weekly_begin_on_hand_units_check     | CHECK       | CHECK ((begin_on_hand_units >= 0))                                                                                               |
| fact_inventory_weekly_check                         | CHECK       | CHECK ((end_on_hand_units = ((((begin_on_hand_units + units_received) - units_sold) + units_returned_to_stock) - shrink_units))) |
| fact_inventory_weekly_days_out_of_stock_check       | CHECK       | CHECK (((days_out_of_stock >= 0) AND (days_out_of_stock <= 7)))                                                                  |
| fact_inventory_weekly_end_on_hand_units_check       | CHECK       | CHECK ((end_on_hand_units >= 0))                                                                                                 |
| fact_inventory_weekly_fiscal_week_check             | CHECK       | CHECK (((fiscal_week >= 1) AND (fiscal_week <= 53)))                                                                             |
| fact_inventory_weekly_on_order_units_check          | CHECK       | CHECK ((on_order_units >= 0))                                                                                                    |
| fact_inventory_weekly_shrink_units_check            | CHECK       | CHECK ((shrink_units >= 0))                                                                                                      |
| fact_inventory_weekly_units_received_check          | CHECK       | CHECK ((units_received >= 0))                                                                                                    |
| fact_inventory_weekly_units_returned_to_stock_check | CHECK       | CHECK ((units_returned_to_stock >= 0))                                                                                           |
| fact_inventory_weekly_units_sold_check              | CHECK       | CHECK ((units_sold >= 0))                                                                                                        |
| fact_inventory_weekly_store_id_fkey                 | FOREIGN KEY | FOREIGN KEY (store_id) REFERENCES tenant.dim_store(store_id)                                                                     |
| fact_inventory_weekly_sku_fkey                      | FOREIGN KEY | FOREIGN KEY (sku) REFERENCES tenant.dim_product(sku)                                                                             |
| fact_inventory_weekly_pkey                          | PRIMARY KEY | PRIMARY KEY (store_id, sku, fiscal_week)                                                                                         |

## Indexes

| Name                       | Definition                                                                                                              |
| -------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| fact_inventory_weekly_pkey | CREATE UNIQUE INDEX fact_inventory_weekly_pkey ON tenant.fact_inventory_weekly USING btree (store_id, sku, fiscal_week) |
| ix_inventory_weekly_sku    | CREATE INDEX ix_inventory_weekly_sku ON tenant.fact_inventory_weekly USING btree (sku)                                  |
| ix_inventory_week          | CREATE INDEX ix_inventory_week ON tenant.fact_inventory_weekly USING btree (fiscal_week, store_id)                      |

## Relations

![er](tenant.fact_inventory_weekly.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
