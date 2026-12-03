# tenant.sop_chunks

## Description

SOP sections with embeddings (text-embedding-3-small, cosine) and a full-text vector for hybrid retrieval.

## Columns

| Name           | Type         | Default | Nullable | Extra Definition                                                                                                                                                                                                       | Children | Parents                                         | Comment |
| -------------- | ------------ | ------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------- | ----------------------------------------------- | ------- |
| chunk_id       | varchar(40)  |         | false    |                                                                                                                                                                                                                        |          |                                                 |         |
| sop_id         | varchar(20)  |         | false    |                                                                                                                                                                                                                        |          | [tenant.sop_documents](tenant.sop_documents.md) |         |
| section_number | varchar(12)  |         | true     |                                                                                                                                                                                                                        |          |                                                 |         |
| section_title  | varchar(200) |         | false    |                                                                                                                                                                                                                        |          |                                                 |         |
| heading_path   | text         |         | false    |                                                                                                                                                                                                                        |          |                                                 |         |
| content        | text         |         | false    |                                                                                                                                                                                                                        |          |                                                 |         |
| readable_by    | text[]       |         | false    |                                                                                                                                                                                                                        |          |                                                 |         |
| chunk_order    | smallint     |         | false    |                                                                                                                                                                                                                        |          |                                                 |         |
| token_estimate | integer      |         | false    |                                                                                                                                                                                                                        |          |                                                 |         |
| embedding      | vector(1536) |         | false    |                                                                                                                                                                                                                        |          |                                                 |         |
| tsv            | tsvector     |         | true     | GENERATED ALWAYS AS (setweight(to_tsvector('english'::regconfig, (COALESCE(section_title, ''::character varying))::text), 'A'::"char") \|\| setweight(to_tsvector('english'::regconfig, content), 'B'::"char")) STORED |          |                                                 |         |

## Constraints

| Name                   | Type        | Definition                                                                     |
| ---------------------- | ----------- | ------------------------------------------------------------------------------ |
| sop_chunks_sop_id_fkey | FOREIGN KEY | FOREIGN KEY (sop_id) REFERENCES tenant.sop_documents(sop_id) ON DELETE CASCADE |
| sop_chunks_pkey        | PRIMARY KEY | PRIMARY KEY (chunk_id)                                                         |

## Indexes

| Name                    | Definition                                                                                         |
| ----------------------- | -------------------------------------------------------------------------------------------------- |
| sop_chunks_pkey         | CREATE UNIQUE INDEX sop_chunks_pkey ON tenant.sop_chunks USING btree (chunk_id)                    |
| ix_sop_chunks_embedding | CREATE INDEX ix_sop_chunks_embedding ON tenant.sop_chunks USING hnsw (embedding vector_cosine_ops) |
| ix_sop_chunks_tsv       | CREATE INDEX ix_sop_chunks_tsv ON tenant.sop_chunks USING gin (tsv)                                |
| ix_sop_chunks_sop       | CREATE INDEX ix_sop_chunks_sop ON tenant.sop_chunks USING btree (sop_id, chunk_order)              |

## Relations

![er](tenant.sop_chunks.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
