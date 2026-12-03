-- =====================================================================================
-- Tenant schema: client operational data (silver layer)
-- Tenant: Cascade Ridge Outfitters (fictional) - District D10, FY2026 Q3
--
-- Applied by BE/scripts/load_tenant_data.py after the platform's BE/db/tenant/000_platform.sql
-- (which drops and recreates the `tenant` schema), as listed in usecase.yaml binding.tenant.ddl.
--
-- Notes
--  * Every store-scoped table carries store_id -> the column RLS policies will key on.
--  * The FKs between dim_store and dim_employee are circular (store -> its manager,
--    employee -> home store), so they are DEFERRABLE and the load runs in one transaction.
--  * COMMENTs are deliberate: they are the metadata a text-to-SQL layer will read.
-- =====================================================================================

COMMENT ON SCHEMA tenant IS
  'Client (tenant) operational data, silver layer. Cascade Ridge Outfitters, Puget Sound district (D10), FY2026 Q3 (fiscal weeks 27-39, 2026-08-02 to 2026-10-31, NRF 4-5-4 calendar, weeks Sun-Sat).';

SET search_path = tenant;

-- -------------------------------------------------------------------------------------
-- Dimensions
-- -------------------------------------------------------------------------------------
CREATE TABLE dim_store (
    store_id                      varchar(8)   PRIMARY KEY,
    store_name                    varchar(100) NOT NULL,
    store_format                  varchar(20)  NOT NULL CHECK (store_format IN ('Flagship','Suburban','Mall','Power Center')),
    district_id                   varchar(8)   NOT NULL,
    district_name                 varchar(50)  NOT NULL,
    region_id                     varchar(8)   NOT NULL,
    region_name                   varchar(50)  NOT NULL,
    city                          varchar(50)  NOT NULL,
    state                         char(2)      NOT NULL,
    postal_code                   varchar(10)  NOT NULL,
    sq_footage                    integer      NOT NULL CHECK (sq_footage > 0),
    open_date                     date         NOT NULL,
    operating_hours               varchar(20)  NOT NULL,
    store_manager_employee_id     varchar(10),
    district_manager_employee_id  varchar(10),
    store_status                  varchar(10)  NOT NULL
);
COMMENT ON TABLE dim_store IS 'Store master. One row per store. Store format drives structural KPI differences (e.g. mall stores convert lower).';
COMMENT ON COLUMN dim_store.store_format IS 'Flagship, Suburban, Mall or Power Center.';
COMMENT ON COLUMN dim_store.open_date IS 'Store opening date. S104 opened 2024 (newer store).';
COMMENT ON COLUMN dim_store.store_manager_employee_id IS 'FK to dim_employee: current store manager.';
COMMENT ON COLUMN dim_store.district_manager_employee_id IS 'FK to dim_employee: district manager.';

CREATE TABLE dim_product (
    sku              varchar(12)   PRIMARY KEY,
    product_name     varchar(120)  NOT NULL,
    category         varchar(30)   NOT NULL,
    subcategory      varchar(40)   NOT NULL,
    brand            varchar(40)   NOT NULL,
    vendor_name      varchar(60)   NOT NULL,
    unit_cost        numeric(10,2) NOT NULL CHECK (unit_cost >= 0),
    list_price       numeric(10,2) NOT NULL CHECK (list_price >= unit_cost),
    theft_risk_tier  varchar(10)   NOT NULL CHECK (theft_risk_tier IN ('High','Standard')),
    case_pack_qty    integer       NOT NULL CHECK (case_pack_qty > 0),
    seasonality      varchar(20)   NOT NULL,
    product_status   varchar(10)   NOT NULL
);
COMMENT ON TABLE dim_product IS 'Product master. One row per SKU. Not store-scoped (visible to all users).';
COMMENT ON COLUMN dim_product.category IS 'Footwear, Outerwear, Apparel, Camping, Packs & Hydration, Electronics, Accessories.';
COMMENT ON COLUMN dim_product.brand IS 'Ridgeline is the private label. Kestrel (vendor Kestrel Brands Inc.) had a delivery disruption in Q3.';
COMMENT ON COLUMN dim_product.unit_cost IS 'Landed cost per unit, USD.';
COMMENT ON COLUMN dim_product.list_price IS 'Regular retail price per unit, USD.';
COMMENT ON COLUMN dim_product.theft_risk_tier IS 'High = loss-prevention controlled SKU (locked fixture, weekly cycle count) per SOP-DM-002.';
COMMENT ON COLUMN dim_product.seasonality IS 'Year-Round, Back-to-School, Spring/Summer, Fall/Winter.';

CREATE TABLE dim_employee (
    employee_id          varchar(10)   PRIMARY KEY,
    store_id             varchar(8),
    district_id          varchar(8)    NOT NULL,
    first_name           varchar(40)   NOT NULL,
    last_name            varchar(40)   NOT NULL,
    job_title            varchar(40)   NOT NULL,
    employment_type      varchar(10)   NOT NULL CHECK (employment_type IN ('Full-Time','Part-Time')),
    pay_type             varchar(10)   NOT NULL CHECK (pay_type IN ('Salary','Hourly')),
    hourly_rate          numeric(6,2),
    hire_date            date          NOT NULL,
    termination_date     date,
    termination_reason   varchar(60),
    manager_employee_id  varchar(10),
    CHECK (termination_date IS NULL OR termination_date >= hire_date),
    CHECK ((pay_type = 'Hourly') = (hourly_rate IS NOT NULL))
);
COMMENT ON TABLE dim_employee IS 'Employees active at any point in FY2026 Q3. store_id is NULL for district staff. Used for headcount and turnover (DM_05).';
COMMENT ON COLUMN dim_employee.store_id IS 'Home store. NULL for district-level staff.';
COMMENT ON COLUMN dim_employee.job_title IS 'District Manager, Store Manager, Assistant Store Manager, Department Lead, Inventory Specialist, Sales Associate.';
COMMENT ON COLUMN dim_employee.hourly_rate IS 'Base hourly rate, USD. NULL for salaried staff.';
COMMENT ON COLUMN dim_employee.termination_date IS 'NULL while employed. Separation date otherwise.';
COMMENT ON COLUMN dim_employee.termination_reason IS 'Voluntary / Involuntary reason code.';
COMMENT ON COLUMN dim_employee.manager_employee_id IS 'Reports-to employee (self reference).';

-- -------------------------------------------------------------------------------------
-- Facts
-- -------------------------------------------------------------------------------------
CREATE TABLE fact_store_daily (
    store_id               varchar(8)    NOT NULL REFERENCES dim_store,
    business_date          date          NOT NULL,
    fiscal_year            smallint      NOT NULL,
    fiscal_quarter         smallint      NOT NULL,
    fiscal_month           varchar(10)   NOT NULL,
    fiscal_week            smallint      NOT NULL CHECK (fiscal_week BETWEEN 1 AND 53),
    day_of_week            varchar(9)    NOT NULL,
    foot_traffic           integer       NOT NULL CHECK (foot_traffic >= 0),
    transaction_count      integer       NOT NULL CHECK (transaction_count >= 0),
    units_sold             integer       NOT NULL,
    units_returned         integer       NOT NULL,
    gross_sales            numeric(12,2) NOT NULL,
    discount_amount        numeric(12,2) NOT NULL,
    return_amount          numeric(12,2) NOT NULL,
    net_sales              numeric(12,2) NOT NULL,
    scheduled_labor_hours  numeric(7,2)  NOT NULL,
    actual_labor_hours     numeric(7,2)  NOT NULL,
    labor_cost             numeric(10,2) NOT NULL,
    PRIMARY KEY (store_id, business_date),
    CHECK (transaction_count <= foot_traffic)
);
COMMENT ON TABLE fact_store_daily IS 'One row per store per business day: door-counter traffic, POS transactions and sales totals, hourly labor. Sums reconcile exactly to fact_sales_weekly per store-week.';
COMMENT ON COLUMN fact_store_daily.fiscal_month IS 'Fiscal month name on the 4-5-4 calendar: August (wk 27-30), September (wk 31-35), October (wk 36-39).';
COMMENT ON COLUMN fact_store_daily.foot_traffic IS 'Visitors counted at the door (entries).';
COMMENT ON COLUMN fact_store_daily.transaction_count IS 'Completed POS sales transactions. Conversion = transaction_count / foot_traffic.';
COMMENT ON COLUMN fact_store_daily.gross_sales IS 'Units sold x list price, USD.';
COMMENT ON COLUMN fact_store_daily.discount_amount IS 'All discounts: planned promos, price match, service recovery, loyalty. USD.';
COMMENT ON COLUMN fact_store_daily.return_amount IS 'Refund value of customer returns, USD.';
COMMENT ON COLUMN fact_store_daily.net_sales IS 'gross_sales - discount_amount - return_amount. The sales measure used by all KPIs.';
COMMENT ON COLUMN fact_store_daily.scheduled_labor_hours IS 'Hourly-staff hours on the posted schedule (salaried managers excluded).';
COMMENT ON COLUMN fact_store_daily.actual_labor_hours IS 'Hourly-staff hours actually worked (time and attendance). SPLH = net_sales / actual_labor_hours.';
COMMENT ON COLUMN fact_store_daily.labor_cost IS 'Hourly labor cost incl. overtime premium and payroll burden, USD.';

CREATE TABLE fact_sales_weekly (
    store_id          varchar(8)    NOT NULL REFERENCES dim_store,
    sku               varchar(12)   NOT NULL REFERENCES dim_product,
    fiscal_year       smallint      NOT NULL,
    fiscal_week       smallint      NOT NULL CHECK (fiscal_week BETWEEN 1 AND 53),
    week_start_date   date          NOT NULL,
    week_end_date     date          NOT NULL,
    units_sold        integer       NOT NULL CHECK (units_sold >= 0),
    units_returned    integer       NOT NULL CHECK (units_returned >= 0),
    gross_sales       numeric(12,2) NOT NULL,
    discount_amount   numeric(12,2) NOT NULL,
    return_amount     numeric(12,2) NOT NULL,
    net_sales         numeric(12,2) NOT NULL,
    cogs              numeric(12,2) NOT NULL,
    promo_name        varchar(60),
    PRIMARY KEY (store_id, sku, fiscal_week),
    CHECK (week_end_date = week_start_date + 6)
);
COMMENT ON TABLE fact_sales_weekly IS 'POS item sales, one row per store per SKU per fiscal week. Use for category/product/margin analysis. Gross margin % = (net_sales - cogs) / net_sales.';
COMMENT ON COLUMN fact_sales_weekly.cogs IS 'Cost of goods sold for net units (units_sold - units_returned) x unit_cost, USD.';
COMMENT ON COLUMN fact_sales_weekly.promo_name IS 'Planned promotion active for this SKU category that week (Labor Day Camping Sale, Fall Gear Up, Camping Clearance), else NULL.';

CREATE TABLE fact_inventory_weekly (
    store_id                  varchar(8)    NOT NULL REFERENCES dim_store,
    sku                       varchar(12)   NOT NULL REFERENCES dim_product,
    fiscal_year               smallint      NOT NULL,
    fiscal_week               smallint      NOT NULL CHECK (fiscal_week BETWEEN 1 AND 53),
    week_start_date           date          NOT NULL,
    week_end_date             date          NOT NULL,
    begin_on_hand_units       integer       NOT NULL CHECK (begin_on_hand_units >= 0),
    units_received            integer       NOT NULL CHECK (units_received >= 0),
    units_sold                integer       NOT NULL CHECK (units_sold >= 0),
    units_returned_to_stock   integer       NOT NULL CHECK (units_returned_to_stock >= 0),
    shrink_units              integer       NOT NULL CHECK (shrink_units >= 0),
    shrink_retail_value       numeric(12,2) NOT NULL,
    end_on_hand_units         integer       NOT NULL CHECK (end_on_hand_units >= 0),
    on_order_units            integer       NOT NULL CHECK (on_order_units >= 0),
    days_out_of_stock         smallint      NOT NULL CHECK (days_out_of_stock BETWEEN 0 AND 7),
    PRIMARY KEY (store_id, sku, fiscal_week),
    CHECK (end_on_hand_units = begin_on_hand_units + units_received - units_sold + units_returned_to_stock - shrink_units)
);
COMMENT ON TABLE fact_inventory_weekly IS 'Store inventory roll-forward per store per SKU per fiscal week, with out-of-stock days and shrink. OOS rate = SUM(days_out_of_stock) / (COUNT(*) * 7).';
COMMENT ON COLUMN fact_inventory_weekly.units_sold IS 'Equals fact_sales_weekly.units_sold for the same store/sku/week.';
COMMENT ON COLUMN fact_inventory_weekly.shrink_units IS 'Negative inventory adjustments: theft, damage, admin error (cycle counts).';
COMMENT ON COLUMN fact_inventory_weekly.shrink_retail_value IS 'shrink_units x list_price, USD. Shrink % of sales = shrink_retail_value / net_sales.';
COMMENT ON COLUMN fact_inventory_weekly.on_order_units IS 'Ordered but not yet received at week end, incl. vendor-delayed backlog.';
COMMENT ON COLUMN fact_inventory_weekly.days_out_of_stock IS 'Days (0-7) with no sellable unit on the floor: true stock-outs plus on-shelf gaps.';

CREATE TABLE fact_sales_plan (
    store_id               varchar(8)    NOT NULL REFERENCES dim_store,
    fiscal_year            smallint      NOT NULL,
    fiscal_week            smallint      NOT NULL CHECK (fiscal_week BETWEEN 1 AND 53),
    week_start_date        date          NOT NULL,
    week_end_date          date          NOT NULL,
    net_sales_plan         numeric(12,2) NOT NULL,
    gross_margin_pct_plan  numeric(5,2)  NOT NULL,
    labor_hours_budget     numeric(8,2)  NOT NULL,
    labor_cost_budget      numeric(12,2) NOT NULL,
    transactions_plan      integer       NOT NULL,
    PRIMARY KEY (store_id, fiscal_week)
);
COMMENT ON TABLE fact_sales_plan IS 'Financial plan per store per fiscal week (from FP&A). Join to actuals on (store_id, fiscal_week). Plans include planned promotions and are not re-based in season.';
COMMENT ON COLUMN fact_sales_plan.gross_margin_pct_plan IS 'Planned merchandise gross margin %, e.g. 51.7 means 51.7%.';

-- -------------------------------------------------------------------------------------
-- Circular / self references (deferrable so the load can run in one transaction)
-- -------------------------------------------------------------------------------------
ALTER TABLE dim_store
  ADD CONSTRAINT fk_store_manager  FOREIGN KEY (store_manager_employee_id)    REFERENCES dim_employee DEFERRABLE INITIALLY DEFERRED,
  ADD CONSTRAINT fk_district_mgr   FOREIGN KEY (district_manager_employee_id) REFERENCES dim_employee DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE dim_employee
  ADD CONSTRAINT fk_employee_store   FOREIGN KEY (store_id)            REFERENCES dim_store    DEFERRABLE INITIALLY DEFERRED,
  ADD CONSTRAINT fk_employee_manager FOREIGN KEY (manager_employee_id) REFERENCES dim_employee DEFERRABLE INITIALLY DEFERRED;

-- -------------------------------------------------------------------------------------
-- Indexes for common access paths (store + time filters, product joins)
-- -------------------------------------------------------------------------------------
CREATE INDEX ix_store_daily_week     ON fact_store_daily      (fiscal_week, store_id);
CREATE INDEX ix_sales_weekly_sku     ON fact_sales_weekly     (sku);
CREATE INDEX ix_sales_weekly_week    ON fact_sales_weekly     (fiscal_week, store_id);
CREATE INDEX ix_inventory_weekly_sku ON fact_inventory_weekly (sku);
CREATE INDEX ix_inventory_week       ON fact_inventory_weekly (fiscal_week, store_id);
CREATE INDEX ix_employee_store       ON dim_employee          (store_id);
