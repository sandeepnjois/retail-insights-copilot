# app.users

## Description

Application users. employee_id links to the tenant HR record; it is a soft reference because tenant data is reloaded independently.

## Columns

| Name          | Type                     | Default                                  | Nullable | Children                                                                                                                                                                                                                                                              | Parents                                       | Comment |
| ------------- | ------------------------ | ---------------------------------------- | -------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------- | ------- |
| user_id       | uuid                     | gen_random_uuid()                        | false    | [app.user_personas](app.user_personas.md) [app.user_data_access](app.user_data_access.md) [app.user_preferences](app.user_preferences.md) [app.message_feedback](app.message_feedback.md) [app.user_roles](app.user_roles.md) [app.user_uploads](app.user_uploads.md) |                                               |         |
| tenant_id     | uuid                     |                                          | false    |                                                                                                                                                                                                                                                                       | [app.tenants](app.tenants.md)                 |         |
| username      | varchar(60)              |                                          | false    |                                                                                                                                                                                                                                                                       |                                               |         |
| email         | varchar(254)             |                                          | false    |                                                                                                                                                                                                                                                                       |                                               |         |
| display_name  | varchar(120)             |                                          | false    |                                                                                                                                                                                                                                                                       |                                               |         |
| employee_id   | varchar(10)              |                                          | true     |                                                                                                                                                                                                                                                                       | [tenant.dim_employee](tenant.dim_employee.md) |         |
| timezone      | varchar(50)              | 'America/Los_Angeles'::character varying | false    |                                                                                                                                                                                                                                                                       |                                               |         |
| locale        | varchar(10)              | 'en-US'::character varying               | false    |                                                                                                                                                                                                                                                                       |                                               |         |
| is_active     | boolean                  | true                                     | false    |                                                                                                                                                                                                                                                                       |                                               |         |
| last_login_at | timestamp with time zone |                                          | true     |                                                                                                                                                                                                                                                                       |                                               |         |
| created_at    | timestamp with time zone | now()                                    | false    |                                                                                                                                                                                                                                                                       |                                               |         |
| updated_at    | timestamp with time zone | now()                                    | false    |                                                                                                                                                                                                                                                                       |                                               |         |

## Constraints

| Name                         | Type        | Definition                                                                  |
| ---------------------------- | ----------- | --------------------------------------------------------------------------- |
| users_tenant_id_fkey         | FOREIGN KEY | FOREIGN KEY (tenant_id) REFERENCES app.tenants(tenant_id) ON DELETE CASCADE |
| users_pkey                   | PRIMARY KEY | PRIMARY KEY (user_id)                                                       |
| users_tenant_id_username_key | UNIQUE      | UNIQUE (tenant_id, username)                                                |

## Indexes

| Name                         | Definition                                                                                      |
| ---------------------------- | ----------------------------------------------------------------------------------------------- |
| users_pkey                   | CREATE UNIQUE INDEX users_pkey ON app.users USING btree (user_id)                               |
| users_tenant_id_username_key | CREATE UNIQUE INDEX users_tenant_id_username_key ON app.users USING btree (tenant_id, username) |
| ux_users_email               | CREATE UNIQUE INDEX ux_users_email ON app.users USING btree (tenant_id, lower((email)::text))   |

## Triggers

| Name              | Definition                                                                                                       |
| ----------------- | ---------------------------------------------------------------------------------------------------------------- |
| trg_users_updated | CREATE TRIGGER trg_users_updated BEFORE UPDATE ON app.users FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at() |

## Relations

![er](app.users.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
