# app.conversations

## Description

Chat threads. Owned by one user, run under one persona (which fixes KPIs, data scope and system prompt for the thread).

## Columns

| Name                    | Type                     | Default                     | Nullable | Children                                                                                | Parents                                   | Comment |
| ----------------------- | ------------------------ | --------------------------- | -------- | --------------------------------------------------------------------------------------- | ----------------------------------------- | ------- |
| conversation_id         | uuid                     | gen_random_uuid()           | false    | [app.messages](app.messages.md) [app.conversation_uploads](app.conversation_uploads.md) | [app.messages](app.messages.md)           |         |
| tenant_id               | uuid                     |                             | false    |                                                                                         | [app.tenants](app.tenants.md)             |         |
| user_id                 | uuid                     |                             | false    |                                                                                         | [app.user_personas](app.user_personas.md) |         |
| persona_id              | uuid                     |                             | false    |                                                                                         | [app.user_personas](app.user_personas.md) |         |
| title                   | varchar(200)             |                             | true     |                                                                                         |                                           |         |
| title_source            | varchar(10)              | 'auto'::character varying   | false    |                                                                                         |                                           |         |
| model                   | varchar(60)              |                             | true     |                                                                                         |                                           |         |
| current_leaf_message_id | uuid                     |                             | true     |                                                                                         | [app.messages](app.messages.md)           |         |
| status                  | varchar(10)              | 'active'::character varying | false    |                                                                                         |                                           |         |
| is_pinned               | boolean                  | false                       | false    |                                                                                         |                                           |         |
| metadata                | jsonb                    | '{}'::jsonb                 | false    |                                                                                         |                                           |         |
| created_at              | timestamp with time zone | now()                       | false    |                                                                                         |                                           |         |
| updated_at              | timestamp with time zone | now()                       | false    |                                                                                         |                                           |         |
| last_message_at         | timestamp with time zone |                             | true     |                                                                                         |                                           |         |
| archived_at             | timestamp with time zone |                             | true     |                                                                                         |                                           |         |
| deleted_at              | timestamp with time zone |                             | true     |                                                                                         |                                           |         |

## Constraints

| Name                                  | Type        | Definition                                                                                                                                 |
| ------------------------------------- | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| conversations_check                   | CHECK       | CHECK ((((status)::text = 'deleted'::text) = (deleted_at IS NOT NULL)))                                                                    |
| conversations_status_check            | CHECK       | CHECK (((status)::text = ANY ((ARRAY['active'::character varying, 'archived'::character varying, 'deleted'::character varying])::text[]))) |
| conversations_title_source_check      | CHECK       | CHECK (((title_source)::text = ANY ((ARRAY['auto'::character varying, 'user'::character varying])::text[])))                               |
| conversations_tenant_id_fkey          | FOREIGN KEY | FOREIGN KEY (tenant_id) REFERENCES app.tenants(tenant_id) ON DELETE CASCADE                                                                |
| conversations_user_id_persona_id_fkey | FOREIGN KEY | FOREIGN KEY (user_id, persona_id) REFERENCES app.user_personas(user_id, persona_id)                                                        |
| conversations_pkey                    | PRIMARY KEY | PRIMARY KEY (conversation_id)                                                                                                              |
| fk_conversation_current_leaf          | FOREIGN KEY | FOREIGN KEY (conversation_id, current_leaf_message_id) REFERENCES app.messages(conversation_id, message_id) DEFERRABLE INITIALLY DEFERRED  |

## Indexes

| Name                     | Definition                                                                                                                     |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------ |
| conversations_pkey       | CREATE UNIQUE INDEX conversations_pkey ON app.conversations USING btree (conversation_id)                                      |
| ix_conversations_sidebar | CREATE INDEX ix_conversations_sidebar ON app.conversations USING btree (user_id, status, is_pinned DESC, last_message_at DESC) |

## Triggers

| Name                      | Definition                                                                                                                       |
| ------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| trg_conversations_updated | CREATE TRIGGER trg_conversations_updated BEFORE UPDATE ON app.conversations FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at() |

## Relations

![er](app.conversations.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
