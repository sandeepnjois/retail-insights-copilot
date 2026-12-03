# app.kpi_definitions

## Description

Governed KPI definitions (semantic layer). The assistant should compute KPIs from sql_template rather than inventing formulas.

## Columns

| Name                | Type                     | Default                    | Nullable | Children                                                                                                              | Parents                         | Comment |
| ------------------- | ------------------------ | -------------------------- | -------- | --------------------------------------------------------------------------------------------------------------------- | ------------------------------- | ------- |
| kpi_id              | uuid                     | gen_random_uuid()          | false    | [app.kpi_thresholds](app.kpi_thresholds.md) [app.persona_kpis](app.persona_kpis.md) [app.user_kpis](app.user_kpis.md) |                                 |         |
| tenant_id           | uuid                     |                            | false    |                                                                                                                       | [app.tenants](app.tenants.md)   |         |
| kpi_code            | varchar(12)              |                            | false    |                                                                                                                       |                                 |         |
| kpi_name            | varchar(80)              |                            | false    |                                                                                                                       |                                 |         |
| description         | text                     |                            | false    |                                                                                                                       |                                 |         |
| formula             | text                     |                            | false    |                                                                                                                       |                                 |         |
| unit                | varchar(10)              |                            | false    |                                                                                                                       |                                 |         |
| direction           | varchar(20)              |                            | false    |                                                                                                                       |                                 |         |
| grain               | varchar(80)              |                            | false    |                                                                                                                       |                                 |         |
| evaluate_on         | varchar(40)              | 'value'::character varying | false    |                                                                                                                       |                                 |         |
| source_tables       | text[]                   |                            | false    |                                                                                                                       |                                 |         |
| sql_template        | text                     |                            | false    |                                                                                                                       |                                 |         |
| rollup_sql_template | text                     |                            | false    |                                                                                                                       |                                 |         |
| companion_metrics   | jsonb                    | '{}'::jsonb                | false    |                                                                                                                       |                                 |         |
| sop_refs            | text[]                   | '{}'::text[]               | false    |                                                                                                                       |                                 |         |
| owner_persona_id    | uuid                     |                            | true     |                                                                                                                       | [app.personas](app.personas.md) |         |
| catalog_version     | varchar(10)              |                            | false    |                                                                                                                       |                                 |         |
| is_active           | boolean                  | true                       | false    |                                                                                                                       |                                 |         |
| created_at          | timestamp with time zone | now()                      | false    |                                                                                                                       |                                 |         |
| updated_at          | timestamp with time zone | now()                      | false    |                                                                                                                       |                                 |         |

## Constraints

| Name                                   | Type        | Definition                                                                                                                                                                               |
| -------------------------------------- | ----------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| kpi_definitions_direction_check        | CHECK       | CHECK (((direction)::text = ANY ((ARRAY['higher_is_better'::character varying, 'lower_is_better'::character varying])::text[])))                                                         |
| kpi_definitions_unit_check             | CHECK       | CHECK (((unit)::text = ANY ((ARRAY['percent'::character varying, 'usd'::character varying, 'bps'::character varying, 'count'::character varying, 'ratio'::character varying])::text[]))) |
| kpi_definitions_tenant_id_fkey         | FOREIGN KEY | FOREIGN KEY (tenant_id) REFERENCES app.tenants(tenant_id) ON DELETE CASCADE                                                                                                              |
| kpi_definitions_owner_persona_id_fkey  | FOREIGN KEY | FOREIGN KEY (owner_persona_id) REFERENCES app.personas(persona_id)                                                                                                                       |
| kpi_definitions_pkey                   | PRIMARY KEY | PRIMARY KEY (kpi_id)                                                                                                                                                                     |
| kpi_definitions_tenant_id_kpi_code_key | UNIQUE      | UNIQUE (tenant_id, kpi_code)                                                                                                                                                             |

## Indexes

| Name                                   | Definition                                                                                                          |
| -------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| kpi_definitions_pkey                   | CREATE UNIQUE INDEX kpi_definitions_pkey ON app.kpi_definitions USING btree (kpi_id)                                |
| kpi_definitions_tenant_id_kpi_code_key | CREATE UNIQUE INDEX kpi_definitions_tenant_id_kpi_code_key ON app.kpi_definitions USING btree (tenant_id, kpi_code) |

## Triggers

| Name                 | Definition                                                                                                                    |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| trg_kpi_defs_updated | CREATE TRIGGER trg_kpi_defs_updated BEFORE UPDATE ON app.kpi_definitions FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at() |

## Relations

![er](app.kpi_definitions.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
