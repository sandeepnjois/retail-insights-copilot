-- =====================================================================================
-- Tenant knowledge base: SOP documents chunked by section, embedded for semantic search.
-- SOPs are client content, so they live with the client's data in the tenant schema.
-- Populated by: uv run python scripts/load_sops.py  (called by load_tenant_data.py)
-- =====================================================================================

-- pgvector lives in public (never in tenant: the tenant loader drops that schema with CASCADE)
CREATE EXTENSION IF NOT EXISTS vector SCHEMA public;
SET search_path = tenant, public;

CREATE TABLE tenant.sop_documents (
    sop_id          varchar(20)  PRIMARY KEY,                 -- 'SOP-SM-001'
    title           varchar(200) NOT NULL,
    version         varchar(10)  NOT NULL,
    effective_date  date         NOT NULL,
    next_review     date,
    owner           varchar(200) NOT NULL,
    applies_to      text[]       NOT NULL,                     -- personas / roles who must follow it
    readable_by     text[]       NOT NULL,                     -- personas who may read it (RLS key)
    related_kpis    text[]       NOT NULL DEFAULT '{}',
    related_sops    text[]       NOT NULL DEFAULT '{}',
    classification  varchar(80),
    source_path     text         NOT NULL,
    content_sha256  char(64)     NOT NULL,
    loaded_at       timestamptz  NOT NULL DEFAULT now()
);
COMMENT ON TABLE tenant.sop_documents IS 'Standard operating procedures (org standards). One row per SOP document, metadata from its front matter.';

CREATE TABLE tenant.sop_chunks (
    chunk_id        varchar(40)  PRIMARY KEY,                 -- 'SOP-SM-001#5.4'
    sop_id          varchar(20)  NOT NULL REFERENCES tenant.sop_documents ON DELETE CASCADE,
    section_number  varchar(12),                               -- '5.4'
    section_title   varchar(200) NOT NULL,
    heading_path    text         NOT NULL,                     -- 'SOP-SM-001 › 5. Procedure › 5.4 Vendor or DC supply disruption'
    content         text         NOT NULL,                     -- markdown of the section
    readable_by     text[]       NOT NULL,                     -- copied from the document (RLS key)
    chunk_order     smallint     NOT NULL,
    token_estimate  integer      NOT NULL,
    embedding       vector(1536) NOT NULL,
    tsv             tsvector GENERATED ALWAYS AS (
                      setweight(to_tsvector('english', coalesce(section_title, '')), 'A') ||
                      setweight(to_tsvector('english', content), 'B')) STORED
);
COMMENT ON TABLE tenant.sop_chunks IS 'SOP sections with embeddings (text-embedding-3-small, cosine) and a full-text vector for hybrid retrieval.';
CREATE INDEX ix_sop_chunks_embedding ON tenant.sop_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ix_sop_chunks_tsv       ON tenant.sop_chunks USING gin (tsv);
CREATE INDEX ix_sop_chunks_sop       ON tenant.sop_chunks (sop_id, chunk_order);
