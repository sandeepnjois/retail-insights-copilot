# tenant.dim_product

## Description

Product master. One row per SKU. Not store-scoped (visible to all users).

## Columns

| Name            | Type          | Default | Nullable | Children                                                                                                                | Parents | Comment                                                                                               |
| --------------- | ------------- | ------- | -------- | ----------------------------------------------------------------------------------------------------------------------- | ------- | ----------------------------------------------------------------------------------------------------- |
| sku             | varchar(12)   |         | false    | [tenant.fact_sales_weekly](tenant.fact_sales_weekly.md) [tenant.fact_inventory_weekly](tenant.fact_inventory_weekly.md) |         |                                                                                                       |
| product_name    | varchar(120)  |         | false    |                                                                                                                         |         |                                                                                                       |
| category        | varchar(30)   |         | false    |                                                                                                                         |         | Footwear, Outerwear, Apparel, Camping, Packs & Hydration, Electronics, Accessories.                   |
| subcategory     | varchar(40)   |         | false    |                                                                                                                         |         |                                                                                                       |
| brand           | varchar(40)   |         | false    |                                                                                                                         |         | Ridgeline is the private label. Kestrel (vendor Kestrel Brands Inc.) had a delivery disruption in Q3. |
| vendor_name     | varchar(60)   |         | false    |                                                                                                                         |         |                                                                                                       |
| unit_cost       | numeric(10,2) |         | false    |                                                                                                                         |         | Landed cost per unit, USD.                                                                            |
| list_price      | numeric(10,2) |         | false    |                                                                                                                         |         | Regular retail price per unit, USD.                                                                   |
| theft_risk_tier | varchar(10)   |         | false    |                                                                                                                         |         | High = loss-prevention controlled SKU (locked fixture, weekly cycle count) per SOP-DM-002.            |
| case_pack_qty   | integer       |         | false    |                                                                                                                         |         |                                                                                                       |
| seasonality     | varchar(20)   |         | false    |                                                                                                                         |         | Year-Round, Back-to-School, Spring/Summer, Fall/Winter.                                               |
| product_status  | varchar(10)   |         | false    |                                                                                                                         |         |                                                                                                       |

## Constraints

| Name                              | Type        | Definition                                                                                                          |
| --------------------------------- | ----------- | ------------------------------------------------------------------------------------------------------------------- |
| dim_product_case_pack_qty_check   | CHECK       | CHECK ((case_pack_qty > 0))                                                                                         |
| dim_product_check                 | CHECK       | CHECK ((list_price >= unit_cost))                                                                                   |
| dim_product_theft_risk_tier_check | CHECK       | CHECK (((theft_risk_tier)::text = ANY ((ARRAY['High'::character varying, 'Standard'::character varying])::text[]))) |
| dim_product_unit_cost_check       | CHECK       | CHECK ((unit_cost >= (0)::numeric))                                                                                 |
| dim_product_pkey                  | PRIMARY KEY | PRIMARY KEY (sku)                                                                                                   |

## Indexes

| Name             | Definition                                                                   |
| ---------------- | ---------------------------------------------------------------------------- |
| dim_product_pkey | CREATE UNIQUE INDEX dim_product_pkey ON tenant.dim_product USING btree (sku) |

## Relations

![er](tenant.dim_product.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
