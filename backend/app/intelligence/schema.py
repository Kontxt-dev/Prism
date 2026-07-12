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
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS files (
    file_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    path TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    language TEXT,
    domain TEXT,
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
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    signature TEXT,
    docstring TEXT,
    signature_hash TEXT NOT NULL,
    summary TEXT,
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
"""
