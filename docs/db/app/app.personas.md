# app.personas

## Description

Business personas (store manager, district manager). Drives default KPIs, data scope level and the assistant system prompt.

## Columns

| Name                  | Type                     | Default           | Nullable | Children                                                                                                                        | Parents                       | Comment                                                                                                                                                          |
| --------------------- | ------------------------ | ----------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------- | ----------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| persona_id            | uuid                     | gen_random_uuid() | false    | [app.user_personas](app.user_personas.md) [app.kpi_definitions](app.kpi_definitions.md) [app.persona_kpis](app.persona_kpis.md) |                               |                                                                                                                                                                  |
| tenant_id             | uuid                     |                   | false    |                                                                                                                                 | [app.tenants](app.tenants.md) |                                                                                                                                                                  |
| persona_code          | varchar(40)              |                   | false    |                                                                                                                                 |                               |                                                                                                                                                                  |
| display_name          | varchar(80)              |                   | false    |                                                                                                                                 |                               |                                                                                                                                                                  |
| description           | text                     |                   | false    |                                                                                                                                 |                               |                                                                                                                                                                  |
| data_scope_level      | varchar(12)              |                   | false    |                                                                                                                                 |                               |                                                                                                                                                                  |
| review_cadence        | text                     |                   | true     |                                                                                                                                 |                               |                                                                                                                                                                  |
| system_prompt         | text                     |                   | false    |                                                                                                                                 |                               | Template with {placeholders}. Rendered at conversation start and stored as that conversation's root system message, so later prompt edits never rewrite history. |
| system_prompt_version | integer                  | 1                 | false    |                                                                                                                                 |                               |                                                                                                                                                                  |
| is_active             | boolean                  | true              | false    |                                                                                                                                 |                               |                                                                                                                                                                  |
| created_at            | timestamp with time zone | now()             | false    |                                                                                                                                 |                               |                                                                                                                                                                  |
| updated_at            | timestamp with time zone | now()             | false    |                                                                                                                                 |                               |                                                                                                                                                                  |

## Constraints

| Name                                | Type        | Definition                                                                                                                                                                          |
| ----------------------------------- | ----------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| personas_data_scope_level_check     | CHECK       | CHECK (((data_scope_level)::text = ANY ((ARRAY['STORE'::character varying, 'DISTRICT'::character varying, 'REGION'::character varying, 'ENTERPRISE'::character varying])::text[]))) |
| personas_tenant_id_fkey             | FOREIGN KEY | FOREIGN KEY (tenant_id) REFERENCES app.tenants(tenant_id) ON DELETE CASCADE                                                                                                         |
| personas_pkey                       | PRIMARY KEY | PRIMARY KEY (persona_id)                                                                                                                                                            |
| personas_tenant_id_persona_code_key | UNIQUE      | UNIQUE (tenant_id, persona_code)                                                                                                                                                    |

## Indexes

| Name                                | Definition                                                                                                    |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| personas_pkey                       | CREATE UNIQUE INDEX personas_pkey ON app.personas USING btree (persona_id)                                    |
| personas_tenant_id_persona_code_key | CREATE UNIQUE INDEX personas_tenant_id_persona_code_key ON app.personas USING btree (tenant_id, persona_code) |

## Triggers

| Name                 | Definition                                                                                                             |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| trg_personas_updated | CREATE TRIGGER trg_personas_updated BEFORE UPDATE ON app.personas FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at() |

## Relations

![er](app.personas.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
