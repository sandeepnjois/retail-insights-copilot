-- =====================================================================================
-- Tenant schema, platform part (applied last): the knowledge base and the agent role's grants.
--
-- Knowledge documents are client content (the pack's knowledge folder: markdown with YAML
-- front matter), so they live with the client's data in the tenant schema, chunked by
-- section and embedded for hybrid search. Populated by rag/knowledge.py (called by
-- load_tenant_data.py). Readable per persona: readable_by is the RLS key.
-- =====================================================================================

-- pgvector lives in public (never in tenant: the tenant loader drops that schema with CASCADE)
CREATE EXTENSION IF NOT EXISTS vector SCHEMA public;
SET search_path = tenant, public;

CREATE TABLE tenant.kb_documents (
    doc_id          varchar(40)  PRIMARY KEY,                 -- from the front matter
    title           varchar(200) NOT NULL,
    version         varchar(10)  NOT NULL,
    effective_date  date,
    next_review     date,
    owner           varchar(200),
    applies_to      text[]       NOT NULL DEFAULT '{}',        -- personas / roles who must follow it
    readable_by     text[]       NOT NULL,                     -- personas who may read it (RLS key)
    related_kpis    text[]       NOT NULL DEFAULT '{}',
    related_docs    text[]       NOT NULL DEFAULT '{}',
    classification  varchar(80),
    source_path     text         NOT NULL,
    content_sha256  char(64)     NOT NULL,
    loaded_at       timestamptz  NOT NULL DEFAULT now()
);
COMMENT ON TABLE tenant.kb_documents IS 'Knowledge documents (the organisation''s standards and procedures). One row per document, metadata from its front matter.';

CREATE TABLE tenant.kb_chunks (
    chunk_id        varchar(60)  PRIMARY KEY,                 -- '<doc_id>#<section>'
    doc_id          varchar(40)  NOT NULL REFERENCES tenant.kb_documents ON DELETE CASCADE,
    section_number  varchar(12),                               -- '5.4'
    section_title   varchar(200) NOT NULL,
    heading_path    text         NOT NULL,                     -- '<doc_id> › 5. Procedure › 5.4 <title>'
    content         text         NOT NULL,                     -- markdown of the section
    readable_by     text[]       NOT NULL,                     -- copied from the document (RLS key)
    chunk_order     smallint     NOT NULL,
    token_estimate  integer      NOT NULL,
    embedding       vector(1536) NOT NULL,
    tsv             tsvector GENERATED ALWAYS AS (
                      setweight(to_tsvector('english', coalesce(section_title, '')), 'A') ||
                      setweight(to_tsvector('english', content), 'B')) STORED
);
COMMENT ON TABLE tenant.kb_chunks IS 'Knowledge document sections with embeddings (cosine) and a full-text vector for hybrid retrieval.';
CREATE INDEX ix_kb_chunks_embedding ON tenant.kb_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ix_kb_chunks_tsv       ON tenant.kb_chunks USING gin (tsv);
CREATE INDEX ix_kb_chunks_doc       ON tenant.kb_chunks (doc_id, chunk_order);

-- Only documents readable by the caller's persona
ALTER TABLE tenant.kb_documents ENABLE ROW LEVEL SECURITY;
CREATE POLICY persona_scope ON tenant.kb_documents FOR SELECT USING (current_setting('app.persona', true) = ANY (readable_by));
ALTER TABLE tenant.kb_chunks ENABLE ROW LEVEL SECURITY;
CREATE POLICY persona_scope ON tenant.kb_chunks FOR SELECT USING (current_setting('app.persona', true) = ANY (readable_by));

-- Grants for the agent role (re-applied on every tenant reload, after the pack's tables exist)
GRANT USAGE ON SCHEMA tenant TO copilot_agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA tenant TO copilot_agent_ro;
GRANT EXECUTE ON FUNCTION tenant.allowed_scope() TO copilot_agent_ro;
