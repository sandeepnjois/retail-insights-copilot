# tenant.fact_store_daily

## Description

One row per store per business day: door-counter traffic, POS transactions and sales totals, hourly labor. Sums reconcile exactly to fact_sales_weekly per store-week.

## Columns

| Name                  | Type          | Default | Nullable | Children | Parents                                 | Comment                                                                                               |
| --------------------- | ------------- | ------- | -------- | -------- | --------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| store_id              | varchar(8)    |         | false    |          | [tenant.dim_store](tenant.dim_store.md) |                                                                                                       |
| business_date         | date          |         | false    |          |                                         |                                                                                                       |
| fiscal_year           | smallint      |         | false    |          |                                         |                                                                                                       |
| fiscal_quarter        | smallint      |         | false    |          |                                         |                                                                                                       |
| fiscal_month          | varchar(10)   |         | false    |          |                                         | Fiscal month name on the 4-5-4 calendar: August (wk 27-30), September (wk 31-35), October (wk 36-39). |
| fiscal_week           | smallint      |         | false    |          |                                         |                                                                                                       |
| day_of_week           | varchar(9)    |         | false    |          |                                         |                                                                                                       |
| foot_traffic          | integer       |         | false    |          |                                         | Visitors counted at the door (entries).                                                               |
| transaction_count     | integer       |         | false    |          |                                         | Completed POS sales transactions. Conversion = transaction_count / foot_traffic.                      |
| units_sold            | integer       |         | false    |          |                                         |                                                                                                       |
| units_returned        | integer       |         | false    |          |                                         |                                                                                                       |
| gross_sales           | numeric(12,2) |         | false    |          |                                         | Units sold x list price, USD.                                                                         |
| discount_amount       | numeric(12,2) |         | false    |          |                                         | All discounts: planned promos, price match, service recovery, loyalty. USD.                           |
| return_amount         | numeric(12,2) |         | false    |          |                                         | Refund value of customer returns, USD.                                                                |
| net_sales             | numeric(12,2) |         | false    |          |                                         | gross_sales - discount_amount - return_amount. The sales measure used by all KPIs.                    |
| scheduled_labor_hours | numeric(7,2)  |         | false    |          |                                         | Hourly-staff hours on the posted schedule (salaried managers excluded).                               |
| actual_labor_hours    | numeric(7,2)  |         | false    |          |                                         | Hourly-staff hours actually worked (time and attendance). SPLH = net_sales / actual_labor_hours.      |
| labor_cost            | numeric(10,2) |         | false    |          |                                         | Hourly labor cost incl. overtime premium and payroll burden, USD.                                     |

## Constraints

| Name                                     | Type        | Definition                                                   |
| ---------------------------------------- | ----------- | ------------------------------------------------------------ |
| fact_store_daily_check                   | CHECK       | CHECK ((transaction_count <= foot_traffic))                  |
| fact_store_daily_fiscal_week_check       | CHECK       | CHECK (((fiscal_week >= 1) AND (fiscal_week <= 53)))         |
| fact_store_daily_foot_traffic_check      | CHECK       | CHECK ((foot_traffic >= 0))                                  |
| fact_store_daily_transaction_count_check | CHECK       | CHECK ((transaction_count >= 0))                             |
| fact_store_daily_store_id_fkey           | FOREIGN KEY | FOREIGN KEY (store_id) REFERENCES tenant.dim_store(store_id) |
| fact_store_daily_pkey                    | PRIMARY KEY | PRIMARY KEY (store_id, business_date)                        |

## Indexes

| Name                  | Definition                                                                                                 |
| --------------------- | ---------------------------------------------------------------------------------------------------------- |
| fact_store_daily_pkey | CREATE UNIQUE INDEX fact_store_daily_pkey ON tenant.fact_store_daily USING btree (store_id, business_date) |
| ix_store_daily_week   | CREATE INDEX ix_store_daily_week ON tenant.fact_store_daily USING btree (fiscal_week, store_id)            |

## Relations

![er](tenant.fact_store_daily.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
