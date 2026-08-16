INTELLIGENCE_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS project_index (
    project_id TEXT PRIMARY KEY,
    merkle_root TEXT,
    index_generation INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    file_count INTEGER NOT NULL DEFAULT 0,
    symbol_count INTEGER NOT NULL DEFAULT 0,
    last_batch_seq INTEGER NOT NULL DEFAULT 0,
    published_manifest_id TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS index_manifests (
    manifest_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    source_stream TEXT NOT NULL,
    index_generation INTEGER NOT NULL,
    batch_seq INTEGER NOT NULL,
    merkle_root TEXT,
    file_count INTEGER NOT NULL,
    symbol_count INTEGER NOT NULL,
    chunk_count INTEGER NOT NULL,
    edge_count INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_manifest_project ON index_manifests(project_id, source_stream, index_generation);

CREATE TABLE IF NOT EXISTS files (
    file_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    path TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    language TEXT,
    domain TEXT,
    file_class TEXT NOT NULL DEFAULT 'production',
    source_stream TEXT NOT NULL DEFAULT 'remote',
    remote_hash TEXT,
    local_hash TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    index_generation INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(project_id, path)
);

CREATE INDEX IF NOT EXISTS idx_files_project ON files(project_id);
CREATE INDEX IF NOT EXISTS idx_files_project_status ON files(project_id, status);

CREATE TABLE IF NOT EXISTS symbols (
    symbol_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    receiver TEXT,
    scope TEXT,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    signature TEXT,
    docstring TEXT,
    body_snippet TEXT,
    signature_hash TEXT NOT NULL,
    evidence_id TEXT,
    evidence_json TEXT,
    summary TEXT,
    embed_text_hash TEXT,
    vector_status TEXT NOT NULL DEFAULT 'pending',
    summary_status TEXT NOT NULL DEFAULT 'pending',
    community_id INTEGER,
    status TEXT NOT NULL DEFAULT 'active',
    index_generation INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(file_id) REFERENCES files(file_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_symbols_project ON symbols(project_id);
CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_id);
CREATE INDEX IF NOT EXISTS idx_symbols_path ON symbols(project_id, file_path);
CREATE INDEX IF NOT EXISTS idx_symbols_status ON symbols(project_id, status);

CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(
    symbol_id UNINDEXED,
    qualified_name,
    signature,
    file_path,
    summary
);

CREATE TABLE IF NOT EXISTS symbol_edges (
    edge_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    from_symbol_id TEXT NOT NULL,
    to_symbol_id TEXT,
    to_qualified_name TEXT,
    edge_type TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0,
    confidence_label TEXT NOT NULL DEFAULT 'extracted',
    status TEXT NOT NULL DEFAULT 'active',
    FOREIGN KEY(from_symbol_id) REFERENCES symbols(symbol_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_edges_project ON symbol_edges(project_id);
CREATE INDEX IF NOT EXISTS idx_edges_from ON symbol_edges(from_symbol_id);
CREATE INDEX IF NOT EXISTS idx_edges_to ON symbol_edges(to_symbol_id);

CREATE TABLE IF NOT EXISTS sync_batches (
    project_id TEXT NOT NULL,
    batch_seq INTEGER NOT NULL,
    applied_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY(project_id, batch_seq)
);

CREATE TABLE IF NOT EXISTS sync_batch_ledger (
    project_id TEXT NOT NULL,
    source_stream TEXT NOT NULL,
    batch_seq INTEGER NOT NULL,
    applied_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY(project_id, source_stream, batch_seq)
);

CREATE TABLE IF NOT EXISTS source_batch_state (
    project_id TEXT NOT NULL,
    source_stream TEXT NOT NULL,
    last_batch_seq INTEGER NOT NULL DEFAULT 0,
    last_index_generation INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY(project_id, source_stream)
);

CREATE TABLE IF NOT EXISTS code_chunks (
    chunk_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    symbol_id TEXT,
    chunk_index INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'symbol_body',
    language TEXT,
    source_stream TEXT,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    text TEXT NOT NULL,
    evidence_id TEXT,
    evidence_json TEXT,
    embed_text_hash TEXT,
    vector_status TEXT NOT NULL DEFAULT 'pending',
    status TEXT NOT NULL DEFAULT 'active',
    index_generation INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_code_chunks_project ON code_chunks(project_id);
CREATE INDEX IF NOT EXISTS idx_code_chunks_symbol ON code_chunks(symbol_id);
CREATE INDEX IF NOT EXISTS idx_code_chunks_path ON code_chunks(project_id, file_path);
CREATE INDEX IF NOT EXISTS idx_code_chunks_status ON code_chunks(project_id, status);

CREATE VIRTUAL TABLE IF NOT EXISTS code_chunks_fts USING fts5(
    chunk_id UNINDEXED,
    file_path,
    text
);

CREATE TABLE IF NOT EXISTS graph_insights (
    project_id TEXT PRIMARY KEY,
    god_nodes_json TEXT,
    surprising_json TEXT,
    questions_json TEXT,
    communities_json TEXT,
    graph_diff_json TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS graph_snapshots (
    project_id TEXT NOT NULL,
    batch_seq INTEGER NOT NULL,
    symbols_json TEXT NOT NULL,
    edges_json TEXT NOT NULL,
    captured_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY(project_id, batch_seq)
);

CREATE TABLE IF NOT EXISTS work_chunks (
    chunk_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    entity_external_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS embedding_cache (
    embed_text_hash TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    vector_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS summary_cache (
    summary_hash TEXT PRIMARY KEY,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_embedding_cache_created
    ON embedding_cache(created_at, embed_text_hash);
CREATE INDEX IF NOT EXISTS idx_summary_cache_created
    ON summary_cache(created_at, summary_hash);

CREATE INDEX IF NOT EXISTS idx_work_chunks_project ON work_chunks(project_id);
CREATE INDEX IF NOT EXISTS idx_work_chunks_entity ON work_chunks(entity_id);

CREATE VIRTUAL TABLE IF NOT EXISTS work_entities_fts USING fts5(
    entity_id UNINDEXED,
    entity_external_id UNINDEXED,
    title,
    body,
    derived_text
);

CREATE TABLE IF NOT EXISTS precise_symbols (
    precise_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    scip_symbol TEXT NOT NULL,
    display_name TEXT,
    kind TEXT,
    package_name TEXT,
    file_path TEXT,
    start_line INTEGER,
    end_line INTEGER,
    mapped_symbol_id TEXT,
    tool_name TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    index_generation INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_precise_symbols_project ON precise_symbols(project_id, status);
CREATE INDEX IF NOT EXISTS idx_precise_symbols_scip ON precise_symbols(project_id, scip_symbol);
CREATE INDEX IF NOT EXISTS idx_precise_symbols_mapped ON precise_symbols(mapped_symbol_id);

CREATE TABLE IF NOT EXISTS precise_occurrences (
    occurrence_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    scip_symbol TEXT NOT NULL,
    file_path TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    roles INTEGER NOT NULL DEFAULT 0,
    is_definition INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    index_generation INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_precise_occ_project ON precise_occurrences(project_id, status);
CREATE INDEX IF NOT EXISTS idx_precise_occ_path ON precise_occurrences(project_id, file_path);
CREATE INDEX IF NOT EXISTS idx_precise_occ_symbol ON precise_occurrences(project_id, scip_symbol);

CREATE TABLE IF NOT EXISTS project_idf (
    project_id TEXT NOT NULL,
    term TEXT NOT NULL,
    idf REAL NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (project_id, term)
);
CREATE INDEX IF NOT EXISTS idx_project_idf_project ON project_idf(project_id);
"""
