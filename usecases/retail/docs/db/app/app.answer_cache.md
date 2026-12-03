# app.answer_cache

## Description

Semantic answer cache: first questions of chats and the answers they got, reused for the same question in the same scope while data, prompts and model are unchanged.

## Columns

| Name               | Type                     | Default                   | Nullable | Children | Parents                         | Comment                                                                                                                          |
| ------------------ | ------------------------ | ------------------------- | -------- | -------- | ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| entry_id           | uuid                     | gen_random_uuid()         | false    |          |                                 |                                                                                                                                  |
| tenant_id          | uuid                     |                           | false    |          | [app.tenants](app.tenants.md)   |                                                                                                                                  |
| scope_key          | text                     |                           | false    |          |                                 | tenant \| persona \| sorted store ids: answers are shared only between users entitled to exactly the same data.                  |
| persona_code       | varchar(40)              |                           | false    |          |                                 |                                                                                                                                  |
| data_scope         | varchar(8)[]             | '{}'::character varying[] | false    |          |                                 |                                                                                                                                  |
| user_id            | uuid                     |                           | false    |          | [app.users](app.users.md)       |                                                                                                                                  |
| question           | text                     |                           | false    |          |                                 |                                                                                                                                  |
| question_norm      | text                     |                           | false    |          |                                 |                                                                                                                                  |
| entities           | text[]                   | '{}'::text[]              | false    |          |                                 | Distinguishing terms of the question (numbers, periods, ranking and question words, domain terms). Must match exactly for a hit. |
| embedding          | vector(1536)             |                           | false    |          |                                 |                                                                                                                                  |
| source_message_id  | uuid                     |                           | false    |          | [app.messages](app.messages.md) |                                                                                                                                  |
| model              | varchar(80)              |                           | false    |          |                                 |                                                                                                                                  |
| prompts            | jsonb                    | '[]'::jsonb               | false    |          |                                 | Registry prompt versions the answer was produced with; a hit requires each to still be the version served.                       |
| data_version       | character(32)            |                           | false    |          |                                 | Fingerprint of writes to the tenant data and the KPI / persona definitions when the answer was produced.                         |
| context_version    | character(32)            |                           | false    |          |                                 | Fingerprint of the use-case profile (prompt variables) when the answer was produced.                                             |
| hits               | integer                  | 0                         | false    |          |                                 |                                                                                                                                  |
| last_hit_at        | timestamp with time zone |                           | true     |          |                                 |                                                                                                                                  |
| created_at         | timestamp with time zone | now()                     | false    |          |                                 |                                                                                                                                  |
| expires_at         | timestamp with time zone |                           | false    |          |                                 |                                                                                                                                  |
| invalidated_at     | timestamp with time zone |                           | true     |          |                                 |                                                                                                                                  |
| invalidated_reason | varchar(40)              |                           | true     |          |                                 | thumbs_down \| refreshed \| flushed                                                                                              |

## Constraints

| Name                                | Type        | Definition                                                                            |
| ----------------------------------- | ----------- | ------------------------------------------------------------------------------------- |
| answer_cache_tenant_id_fkey         | FOREIGN KEY | FOREIGN KEY (tenant_id) REFERENCES app.tenants(tenant_id) ON DELETE CASCADE           |
| answer_cache_user_id_fkey           | FOREIGN KEY | FOREIGN KEY (user_id) REFERENCES app.users(user_id) ON DELETE CASCADE                 |
| answer_cache_source_message_id_fkey | FOREIGN KEY | FOREIGN KEY (source_message_id) REFERENCES app.messages(message_id) ON DELETE CASCADE |
| answer_cache_pkey                   | PRIMARY KEY | PRIMARY KEY (entry_id)                                                                |

## Indexes

| Name                      | Definition                                                                                                                               |
| ------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| answer_cache_pkey         | CREATE UNIQUE INDEX answer_cache_pkey ON app.answer_cache USING btree (entry_id)                                                         |
| ix_answer_cache_lookup    | CREATE INDEX ix_answer_cache_lookup ON app.answer_cache USING btree (scope_key, data_version, expires_at) WHERE (invalidated_at IS NULL) |
| ix_answer_cache_source    | CREATE INDEX ix_answer_cache_source ON app.answer_cache USING btree (source_message_id)                                                  |
| ix_answer_cache_embedding | CREATE INDEX ix_answer_cache_embedding ON app.answer_cache USING hnsw (embedding vector_cosine_ops)                                      |

## Relations

![er](app.answer_cache.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
