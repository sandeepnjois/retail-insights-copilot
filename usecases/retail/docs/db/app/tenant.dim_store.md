# tenant.dim_store

## Description

Store master. One row per store. Store format drives structural KPI differences (e.g. mall stores convert lower).

## Columns

| Name                         | Type         | Default | Nullable | Children                                                                                                                                  | Parents                                       | Comment                                             |
| ---------------------------- | ------------ | ------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------- | --------------------------------------------------- |
| store_id                     | varchar(8)   |         | false    | [tenant.dim_employee](tenant.dim_employee.md) [app.user_data_access](app.user_data_access.md) [app.kpi_thresholds](app.kpi_thresholds.md) |                                               |                                                     |
| store_name                   | varchar(100) |         | false    |                                                                                                                                           |                                               |                                                     |
| store_format                 | varchar(20)  |         | false    |                                                                                                                                           |                                               | Flagship, Suburban, Mall or Power Center.           |
| district_id                  | varchar(8)   |         | false    |                                                                                                                                           |                                               |                                                     |
| district_name                | varchar(50)  |         | false    |                                                                                                                                           |                                               |                                                     |
| region_id                    | varchar(8)   |         | false    |                                                                                                                                           |                                               |                                                     |
| region_name                  | varchar(50)  |         | false    |                                                                                                                                           |                                               |                                                     |
| city                         | varchar(50)  |         | false    |                                                                                                                                           |                                               |                                                     |
| state                        | character(2) |         | false    |                                                                                                                                           |                                               |                                                     |
| postal_code                  | varchar(10)  |         | false    |                                                                                                                                           |                                               |                                                     |
| sq_footage                   | integer      |         | false    |                                                                                                                                           |                                               |                                                     |
| open_date                    | date         |         | false    |                                                                                                                                           |                                               | Store opening date. S104 opened 2024 (newer store). |
| operating_hours              | varchar(20)  |         | false    |                                                                                                                                           |                                               |                                                     |
| store_manager_employee_id    | varchar(10)  |         | true     |                                                                                                                                           | [tenant.dim_employee](tenant.dim_employee.md) | FK to dim_employee: current store manager.          |
| district_manager_employee_id | varchar(10)  |         | true     |                                                                                                                                           | [tenant.dim_employee](tenant.dim_employee.md) | FK to dim_employee: district manager.               |
| store_status                 | varchar(10)  |         | false    |                                                                                                                                           |                                               |                                                     |

## Constraints

| Name                         | Type        | Definition                                                                                                                                                                         |
| ---------------------------- | ----------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| dim_store_sq_footage_check   | CHECK       | CHECK ((sq_footage > 0))                                                                                                                                                           |
| dim_store_store_format_check | CHECK       | CHECK (((store_format)::text = ANY ((ARRAY['Flagship'::character varying, 'Suburban'::character varying, 'Mall'::character varying, 'Power Center'::character varying])::text[]))) |
| dim_store_pkey               | PRIMARY KEY | PRIMARY KEY (store_id)                                                                                                                                                             |
| fk_district_mgr              | FOREIGN KEY | FOREIGN KEY (district_manager_employee_id) REFERENCES tenant.dim_employee(employee_id) DEFERRABLE INITIALLY DEFERRED                                                               |
| fk_store_manager             | FOREIGN KEY | FOREIGN KEY (store_manager_employee_id) REFERENCES tenant.dim_employee(employee_id) DEFERRABLE INITIALLY DEFERRED                                                                  |

## Indexes

| Name           | Definition                                                                    |
| -------------- | ----------------------------------------------------------------------------- |
| dim_store_pkey | CREATE UNIQUE INDEX dim_store_pkey ON tenant.dim_store USING btree (store_id) |

## Relations

![er](tenant.dim_store.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
