-- =====================================================================================
-- app schema · 012 · Generated outputs
--
-- Files the copilot creates for a user from a conversation: documents (DOCX, PDF, Markdown), decks
-- (PPTX), spreadsheets (XLSX, CSV), infographics and generated images (PNG). The bytes live in the
-- object store (tenants/{tenant}/users/{user}/outputs/{file_id}/{filename}); this row is the library
-- entry, the audit record and the recipe (`spec`: the document model the Report Builder wrote, so a
-- file can be rendered again in another format).
-- =====================================================================================

CREATE TABLE app.generated_files (
    file_id          uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid          NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    user_id          uuid          NOT NULL REFERENCES app.users ON DELETE CASCADE,
    conversation_id  uuid          REFERENCES app.conversations ON DELETE SET NULL,
    message_id       uuid          REFERENCES app.messages ON DELETE SET NULL,
    kind             varchar(20)   NOT NULL CHECK (kind IN ('document', 'deck', 'spreadsheet', 'data', 'infographic', 'image')),
    format           varchar(10)   NOT NULL CHECK (format IN ('docx', 'pdf', 'md', 'pptx', 'xlsx', 'csv', 'png')),
    title            varchar(200)  NOT NULL,
    filename         varchar(255)  NOT NULL,
    content_type     varchar(120)  NOT NULL,
    size_bytes       bigint        NOT NULL,
    storage_bucket   varchar(80)   NOT NULL,
    storage_key      text          NOT NULL,
    spec             jsonb,
    source_ids       text[]        NOT NULL DEFAULT '{}',
    meta             jsonb         NOT NULL DEFAULT '{}',
    created_at       timestamptz   NOT NULL DEFAULT now(),
    deleted_at       timestamptz
);
CREATE INDEX ix_generated_files_user ON app.generated_files (user_id, created_at DESC) WHERE deleted_at IS NULL;
CREATE INDEX ix_generated_files_message ON app.generated_files (message_id);
CREATE INDEX ix_generated_files_conversation ON app.generated_files (conversation_id, created_at);
COMMENT ON TABLE app.generated_files IS 'Files the copilot generated for a user (documents, decks, spreadsheets, infographics, images). Bytes in the object store; spec = the document model they were rendered from.';
COMMENT ON COLUMN app.generated_files.source_ids IS 'The conversation sources (D/S/U ids of the output material) the file was built from.';
COMMENT ON COLUMN app.generated_files.meta IS 'pages / slides / sheets / rows, image prompt + model + cost_usd, grounding warnings.';

-- Generated images are priced per image (the gateway reports the cost), charged as their own ledger kind.
ALTER TABLE app.usage_ledger DROP CONSTRAINT usage_ledger_kind_check;
ALTER TABLE app.usage_ledger ADD CONSTRAINT usage_ledger_kind_check
    CHECK (kind IN ('chat_turn', 'suggestions', 'title', 'image'));
