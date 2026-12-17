-- Artha Centralized Brain - core schema (Phase 2).
-- Runs once, when the artha-db volume is first created.
-- To re-apply on an existing database: docker compose exec -T artha-db psql -U artha -d artha_brain < db/init/002_schema.sql

-- One row per source file (Google Drive file id is the natural key).
CREATE TABLE IF NOT EXISTS documents (
    id            BIGSERIAL PRIMARY KEY,
    source        TEXT        NOT NULL DEFAULT 'gdrive',
    source_id     TEXT        NOT NULL,              -- Drive file id
    name          TEXT        NOT NULL,
    mime_type     TEXT,
    project_id    TEXT        NOT NULL,              -- e.g. PRJ-001, from the Drive folder
    access_level  TEXT        NOT NULL DEFAULT 'internal'
                  CHECK (access_level IN ('internal', 'restricted')),
    source_url    TEXT,
    modified_at   TIMESTAMPTZ,                       -- Drive modifiedTime
    content_hash  TEXT,                              -- sha256 of extracted text; skip re-index if unchanged
    chunk_count   INTEGER     NOT NULL DEFAULT 0,
    indexed_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, source_id)
);

-- One row per chunk. project_id and access_level are copied from the document so that
-- the access filter and the vector search run in a single WHERE clause.
CREATE TABLE IF NOT EXISTS chunks (
    id            BIGSERIAL PRIMARY KEY,
    document_id   BIGINT      NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index   INTEGER     NOT NULL,
    content       TEXT        NOT NULL,
    section       TEXT,                              -- heading, when known
    page          INTEGER,                           -- PDF page, when known
    token_count   INTEGER,
    project_id    TEXT        NOT NULL,
    access_level  TEXT        NOT NULL CHECK (access_level IN ('internal', 'restricted')),
    embedding     vector(384) NOT NULL,              -- multilingual-e5-small, L2-normalised
    content_tsv   tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
    UNIQUE (document_id, chunk_index)
);

-- Approximate nearest neighbour search on cosine distance.
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw
    ON chunks USING hnsw (embedding vector_cosine_ops);
-- Access filter.
CREATE INDEX IF NOT EXISTS chunks_acl_idx ON chunks (project_id, access_level);
-- Keyword search (optional hybrid retrieval, Phase 7).
CREATE INDEX IF NOT EXISTS chunks_tsv_idx ON chunks USING gin (content_tsv);
CREATE INDEX IF NOT EXISTS documents_project_idx ON documents (project_id);

-- Audit trail. Stores who asked, what was retrieved and what it cost,
-- but not the question text or answer (only a hash), so the log holds no document content.
CREATE TABLE IF NOT EXISTS audit_log (
    id              BIGSERIAL PRIMARY KEY,
    ts              TIMESTAMPTZ NOT NULL DEFAULT now(),
    username        TEXT        NOT NULL,
    action          TEXT        NOT NULL,            -- ask | reindex | login | login_failed
    question_sha256 TEXT,
    route           TEXT,                            -- registry | documents | both | none
    chunk_ids       BIGINT[],                        -- chunks sent to the LLM
    denied_count    INTEGER,                         -- chunks matched but filtered by access rules
    model           TEXT,
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    latency_ms      INTEGER,
    status          TEXT        NOT NULL DEFAULT 'ok',
    detail          TEXT
);
CREATE INDEX IF NOT EXISTS audit_log_ts_idx ON audit_log (ts DESC);
