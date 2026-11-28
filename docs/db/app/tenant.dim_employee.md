# tenant.dim_employee

## Description

Employees active at any point in FY2026 Q3. store_id is NULL for district staff. Used for headcount and turnover (DM_05).

## Columns

| Name                | Type         | Default | Nullable | Children                                                                                                        | Parents                                       | Comment                                                                                                           |
| ------------------- | ------------ | ------- | -------- | --------------------------------------------------------------------------------------------------------------- | --------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| employee_id         | varchar(10)  |         | false    | [tenant.dim_store](tenant.dim_store.md) [tenant.dim_employee](tenant.dim_employee.md) [app.users](app.users.md) |                                               |                                                                                                                   |
| store_id            | varchar(8)   |         | true     |                                                                                                                 | [tenant.dim_store](tenant.dim_store.md)       | Home store. NULL for district-level staff.                                                                        |
| district_id         | varchar(8)   |         | false    |                                                                                                                 |                                               |                                                                                                                   |
| first_name          | varchar(40)  |         | false    |                                                                                                                 |                                               |                                                                                                                   |
| last_name           | varchar(40)  |         | false    |                                                                                                                 |                                               |                                                                                                                   |
| job_title           | varchar(40)  |         | false    |                                                                                                                 |                                               | District Manager, Store Manager, Assistant Store Manager, Department Lead, Inventory Specialist, Sales Associate. |
| employment_type     | varchar(10)  |         | false    |                                                                                                                 |                                               |                                                                                                                   |
| pay_type            | varchar(10)  |         | false    |                                                                                                                 |                                               |                                                                                                                   |
| hourly_rate         | numeric(6,2) |         | true     |                                                                                                                 |                                               | Base hourly rate, USD. NULL for salaried staff.                                                                   |
| hire_date           | date         |         | false    |                                                                                                                 |                                               |                                                                                                                   |
| termination_date    | date         |         | true     |                                                                                                                 |                                               | NULL while employed. Separation date otherwise.                                                                   |
| termination_reason  | varchar(60)  |         | true     |                                                                                                                 |                                               | Voluntary / Involuntary reason code.                                                                              |
| manager_employee_id | varchar(10)  |         | true     |                                                                                                                 | [tenant.dim_employee](tenant.dim_employee.md) | Reports-to employee (self reference).                                                                             |

## Constraints

| Name                               | Type        | Definition                                                                                                                |
| ---------------------------------- | ----------- | ------------------------------------------------------------------------------------------------------------------------- |
| dim_employee_check                 | CHECK       | CHECK (((termination_date IS NULL) OR (termination_date >= hire_date)))                                                   |
| dim_employee_check1                | CHECK       | CHECK ((((pay_type)::text = 'Hourly'::text) = (hourly_rate IS NOT NULL)))                                                 |
| dim_employee_employment_type_check | CHECK       | CHECK (((employment_type)::text = ANY ((ARRAY['Full-Time'::character varying, 'Part-Time'::character varying])::text[]))) |
| dim_employee_pay_type_check        | CHECK       | CHECK (((pay_type)::text = ANY ((ARRAY['Salary'::character varying, 'Hourly'::character varying])::text[])))              |
| fk_employee_store                  | FOREIGN KEY | FOREIGN KEY (store_id) REFERENCES tenant.dim_store(store_id) DEFERRABLE INITIALLY DEFERRED                                |
| dim_employee_pkey                  | PRIMARY KEY | PRIMARY KEY (employee_id)                                                                                                 |
| fk_employee_manager                | FOREIGN KEY | FOREIGN KEY (manager_employee_id) REFERENCES tenant.dim_employee(employee_id) DEFERRABLE INITIALLY DEFERRED               |

## Indexes

| Name              | Definition                                                                             |
| ----------------- | -------------------------------------------------------------------------------------- |
| dim_employee_pkey | CREATE UNIQUE INDEX dim_employee_pkey ON tenant.dim_employee USING btree (employee_id) |
| ix_employee_store | CREATE INDEX ix_employee_store ON tenant.dim_employee USING btree (store_id)           |

## Relations

![er](tenant.dim_employee.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
