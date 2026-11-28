-- =====================================================================================
-- app schema · 006 · User uploads (ad-hoc analysis over the user's own documents)
--
--  user_uploads          - one row per file a user uploaded (their personal library). The bytes
--                          live in the S3-compatible object store; this row is the metadata,
--                          processing status and the derived tables (spreadsheets as Parquet).
--  upload_chunks         - extracted text, chunked by page / slide / section / sheet, embedded
--                          (pgvector) and full-text indexed. Searched by the user-docs MCP server.
--  conversation_uploads  - which files are attached to which chat. A file is attached with a user
--                          message and stays available for the rest of that conversation; the
--                          same file can be reused in other chats from the library.
--
-- Uploads are the user's data, not tenant data: they are only ever visible to their owner, and
-- only inside the conversations they were attached to.
-- =====================================================================================

CREATE EXTENSION IF NOT EXISTS vector SCHEMA public;

CREATE TABLE app.user_uploads (
    upload_id       uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid          NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    user_id         uuid          NOT NULL REFERENCES app.users ON DELETE CASCADE,
    filename        varchar(255)  NOT NULL,                     -- as uploaded (display name)
    file_ext        varchar(10)   NOT NULL,                     -- pdf, pptx, xlsx, csv, docx, md, txt, ...
    content_type    varchar(127)  NOT NULL,
    doc_kind        varchar(12)   NOT NULL CHECK (doc_kind IN ('pdf','slides','spreadsheet','document','text')),
    size_bytes      bigint        NOT NULL CHECK (size_bytes > 0),
    sha256          char(64)      NOT NULL,
    storage_bucket  varchar(63)   NOT NULL,
    storage_key     text          NOT NULL,                     -- object key of the original file
    status          varchar(12)   NOT NULL DEFAULT 'processing'
                    CHECK (status IN ('processing','ready','failed','deleted')),
    error           text,                                       -- why processing failed
    page_count      integer       CHECK (page_count >= 0),      -- pages / slides / sheets
    char_count      integer       CHECK (char_count >= 0),
    chunk_count     integer       CHECK (chunk_count >= 0),
    tables          jsonb         NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(tables) = 'array'),
    summary         text,                                       -- 1-2 sentence description (LLM)
    metadata        jsonb         NOT NULL DEFAULT '{}',        -- warnings, extractor details
    created_at      timestamptz   NOT NULL DEFAULT now(),
    processed_at    timestamptz,
    deleted_at      timestamptz,
    UNIQUE (storage_bucket, storage_key),
    CHECK ((status = 'deleted') = (deleted_at IS NOT NULL))
);
CREATE INDEX ix_user_uploads_library ON app.user_uploads (user_id, created_at DESC) WHERE status <> 'deleted';
COMMENT ON TABLE app.user_uploads IS 'Files a user uploaded for ad-hoc analysis (their library). Original bytes in the S3-compatible object store at storage_bucket/storage_key; text in app.upload_chunks; spreadsheet sheets as Parquet tables listed in `tables`.';
COMMENT ON COLUMN app.user_uploads.tables IS 'Spreadsheet sheets converted to queryable tables: [{name, sheet, columns:[{name,type}], row_count, storage_key}]. Queried with DuckDB by the user-docs MCP server.';
COMMENT ON COLUMN app.user_uploads.status IS 'processing -> ready | failed. deleted = removed from the library (objects and chunks are purged).';

CREATE TABLE app.upload_chunks (
    upload_id       uuid          NOT NULL REFERENCES app.user_uploads ON DELETE CASCADE,
    chunk_no        integer       NOT NULL CHECK (chunk_no >= 1),
    location        varchar(80)   NOT NULL,                     -- "page 3", "slide 4", "sheet Sales", "section 2"
    page_number     integer,                                    -- page / slide number when there is one
    heading         text,
    content         text          NOT NULL,
    token_estimate  integer       NOT NULL,
    embedding       vector(1536),
    tsv             tsvector GENERATED ALWAYS AS (
                      setweight(to_tsvector('english', coalesce(heading, '')), 'A') ||
                      setweight(to_tsvector('english', content), 'B')) STORED,
    PRIMARY KEY (upload_id, chunk_no)
);
-- No ANN (HNSW) index on purpose: searches are always restricted to the few files attached to one
-- conversation, so an exact scan over those chunks (via the primary key) is both faster and has
-- full recall, where an ANN index would post-filter and drop matches.
CREATE INDEX ix_upload_chunks_tsv ON app.upload_chunks USING gin (tsv);
COMMENT ON TABLE app.upload_chunks IS 'Extracted text of user uploads, one chunk per page / slide / section / sheet summary, embedded for hybrid (semantic + keyword) search.';

CREATE TABLE app.conversation_uploads (
    conversation_id  uuid         NOT NULL REFERENCES app.conversations ON DELETE CASCADE,
    upload_id        uuid         NOT NULL REFERENCES app.user_uploads ON DELETE CASCADE,
    message_id       uuid         REFERENCES app.messages ON DELETE SET NULL,   -- user message it came with
    attached_at      timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (conversation_id, upload_id)
);
CREATE INDEX ix_conversation_uploads_upload ON app.conversation_uploads (upload_id);
COMMENT ON TABLE app.conversation_uploads IS 'Files attached to a chat. Once attached (with a user message) a file is available to every later turn of that conversation.';

-- A file can only be attached to a conversation owned by the same user.
CREATE OR REPLACE FUNCTION app.conversation_uploads_validate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM app.conversations c JOIN app.user_uploads u ON u.user_id = c.user_id
                 WHERE c.conversation_id = NEW.conversation_id AND u.upload_id = NEW.upload_id) THEN
    RAISE EXCEPTION 'upload % does not belong to the owner of conversation %', NEW.upload_id, NEW.conversation_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER trg_conversation_uploads_validate BEFORE INSERT OR UPDATE ON app.conversation_uploads
  FOR EACH ROW EXECUTE FUNCTION app.conversation_uploads_validate();

COMMENT ON COLUMN app.tool_calls.agent_name IS 'copilot (orchestrator) | data_analyst | sop_advisor | document_analyst | viz_designer';
