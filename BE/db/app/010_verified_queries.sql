-- =====================================================================================
-- app schema · 010 · Verified queries (known-good SQL)
--
-- Agent-written SQL behind a 👍 answer, or flagged by an admin from a turn's audit log, becomes a
-- *candidate*. An admin reviews it on the governance screen: names it, lists the questions it
-- answers, parameterises it (:store_id, :first_week, ...) and approves it. Approved queries are
-- embedded by their example questions, and the Data Analyst searches them before writing new SQL
-- (MCP tools search_verified_queries / run_verified_query). Each use is audited in app.tool_calls.
--
--   verified_queries ─< verified_query_sources   evidence: the answers (👍 or admin flag) it came from
--          └────────< verified_query_examples   the questions it answers, embedded for retrieval
-- =====================================================================================

CREATE TABLE app.verified_queries (
    query_id           uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          uuid         NOT NULL REFERENCES app.tenants ON DELETE CASCADE,
    status             varchar(10)  NOT NULL DEFAULT 'candidate'
                                    CHECK (status IN ('candidate', 'approved', 'rejected', 'retired')),
    name               varchar(160),
    description        text,
    questions          text[]       NOT NULL DEFAULT '{}',
    sql_template       text         NOT NULL,
    parameters         jsonb        NOT NULL DEFAULT '[]',
    personas           text[]       NOT NULL DEFAULT '{}',
    original_sql       text         NOT NULL,
    original_question  text,
    sql_fingerprint    char(32)     NOT NULL,
    tables             text[]       NOT NULL DEFAULT '{}',
    version            integer      NOT NULL DEFAULT 0,
    review_note        text,
    reviewed_by        uuid         REFERENCES app.users ON DELETE SET NULL,
    reviewed_at        timestamptz,
    created_at         timestamptz  NOT NULL DEFAULT now(),
    updated_at         timestamptz  NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, sql_fingerprint),
    CHECK (status <> 'approved' OR (name IS NOT NULL AND cardinality(questions) > 0))
);
CREATE INDEX ix_verified_queries_status ON app.verified_queries (tenant_id, status, updated_at DESC);
CREATE TRIGGER trg_verified_queries_updated BEFORE UPDATE ON app.verified_queries
    FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();
COMMENT ON TABLE app.verified_queries IS 'Known-good SQL. Candidates come from agent SQL behind 👍 answers or flagged by admins; approved ones are reused by the Data Analyst instead of writing new SQL.';
COMMENT ON COLUMN app.verified_queries.status IS 'candidate (in the review queue) | approved (served to agents) | rejected | retired (was approved, no longer served)';
COMMENT ON COLUMN app.verified_queries.sql_template IS 'The SELECT with :name placeholders for its parameters. Starts as the original SQL; values are substituted as typed SQL literals at run time and the result passes the SQL guard and RLS.';
COMMENT ON COLUMN app.verified_queries.parameters IS 'Parameter specs: [{name, type (text|integer|number|date|text_list), description, default}]. A parameter without a default must be supplied.';
COMMENT ON COLUMN app.verified_queries.personas IS 'Persona codes that may use the query; empty = every persona. Row-level security still limits the rows.';
COMMENT ON COLUMN app.verified_queries.original_sql IS 'The SQL exactly as the agent wrote it (provenance).';
COMMENT ON COLUMN app.verified_queries.sql_fingerprint IS 'md5 of the normalised original SQL: one candidate per distinct query, however many answers it came from.';
COMMENT ON COLUMN app.verified_queries.version IS 'Incremented on every approval; recorded on each use.';

CREATE TABLE app.verified_query_sources (
    query_id      uuid         NOT NULL REFERENCES app.verified_queries ON DELETE CASCADE,
    message_id    uuid         NOT NULL REFERENCES app.messages ON DELETE CASCADE,
    origin        varchar(10)  NOT NULL CHECK (origin IN ('feedback', 'admin')),
    tool_call_id  uuid         REFERENCES app.tool_calls ON DELETE SET NULL,
    added_by      uuid         REFERENCES app.users ON DELETE SET NULL,
    created_at    timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (query_id, message_id, origin)
);
CREATE INDEX ix_verified_query_sources_message ON app.verified_query_sources (message_id);
COMMENT ON TABLE app.verified_query_sources IS 'Why a query is a candidate: the assistant answers it came from, as a 👍 (feedback) or an admin flag.';

CREATE TABLE app.verified_query_examples (
    query_id   uuid          NOT NULL REFERENCES app.verified_queries ON DELETE CASCADE,
    question   text          NOT NULL,
    embedding  vector(1536)  NOT NULL,
    PRIMARY KEY (query_id, question)
);
CREATE INDEX ix_verified_query_examples_embedding ON app.verified_query_examples USING hnsw (embedding vector_cosine_ops);
COMMENT ON TABLE app.verified_query_examples IS 'Questions an approved query answers (plus its name and description), embedded for retrieval. Rebuilt on every approval.';

-- Each use of a verified query is a run_verified_query row in app.tool_calls (input.query_id).
CREATE INDEX ix_tool_calls_verified ON app.tool_calls ((input->>'query_id')) WHERE tool_name = 'run_verified_query';

CREATE VIEW app.v_verified_query_usage AS
SELECT q.query_id,
       count(tc.tool_call_id)                                  AS uses,
       count(DISTINCT tc.message_id)                           AS answers,
       count(DISTINCT tc.message_id) FILTER (WHERE f.rating = 1)  AS thumbs_up,
       count(DISTINCT tc.message_id) FILTER (WHERE f.rating = -1) AS thumbs_down,
       count(tc.tool_call_id) FILTER (WHERE tc.status <> 'success') AS errors,
       max(tc.created_at)                                      AS last_used_at
FROM app.verified_queries q
LEFT JOIN app.tool_calls tc ON tc.tool_name = 'run_verified_query' AND tc.input->>'query_id' = q.query_id::text
LEFT JOIN app.message_feedback f ON f.message_id = tc.message_id
GROUP BY q.query_id;
COMMENT ON VIEW app.v_verified_query_usage IS 'Per verified query: how often agents ran it, in how many answers, and the 👍/👎 those answers got.';
