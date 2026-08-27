package indexdb

import (
	"database/sql"
	"os"
	"path/filepath"

	_ "modernc.org/sqlite"
)

const schema = `
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS sync_state (
  project_id TEXT NOT NULL,
  root_path TEXT NOT NULL,
  generation INTEGER NOT NULL DEFAULT 0,
  batch_seq INTEGER NOT NULL DEFAULT 0,
  merkle_root TEXT,
  PRIMARY KEY (project_id)
);
CREATE TABLE IF NOT EXISTS file_hashes (
  project_id TEXT NOT NULL,
  path TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  PRIMARY KEY (project_id, path)
);
CREATE TABLE IF NOT EXISTS symbols (
  symbol_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  file_path TEXT NOT NULL,
  qualified_name TEXT NOT NULL,
  kind TEXT NOT NULL,
  signature_hash TEXT NOT NULL
);
`

type Store struct {
	db *sql.DB
}

func Open() (*Store, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return nil, err
	}
	dir := filepath.Join(home, ".prism")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, err
	}
	db, err := sql.Open("sqlite", filepath.Join(dir, "agent-index.db"))
	if err != nil {
		return nil, err
	}
	if _, err := db.Exec(schema); err != nil {
		return nil, err
	}
	return &Store{db: db}, nil
}

func (s *Store) Close() error {
	return s.db.Close()
}

func (s *Store) SaveSyncState(projectID, rootPath string, generation, batchSeq int, merkle string) error {
	_, err := s.db.Exec(
		`INSERT INTO sync_state (project_id, root_path, generation, batch_seq, merkle_root)
		 VALUES (?, ?, ?, ?, ?)
		 ON CONFLICT(project_id) DO UPDATE SET
		   root_path=excluded.root_path, generation=excluded.generation,
		   batch_seq=excluded.batch_seq, merkle_root=excluded.merkle_root`,
		projectID, rootPath, generation, batchSeq, merkle,
	)
	return err
}

type SyncedProject struct {
	ProjectID string
	RootPath  string
}

func (s *Store) ListSyncedProjects() ([]SyncedProject, error) {
	rows, err := s.db.Query(
		`SELECT project_id, root_path FROM sync_state WHERE root_path != ''`,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	out := make([]SyncedProject, 0)
	for rows.Next() {
		var sp SyncedProject
		if err := rows.Scan(&sp.ProjectID, &sp.RootPath); err != nil {
			return nil, err
		}
		out = append(out, sp)
	}
	return out, rows.Err()
}

func (s *Store) LoadSyncState(projectID string) (generation, batchSeq int, merkleRoot string, hashes map[string]string, err error) {
	hashes = map[string]string{}
	row := s.db.QueryRow(`SELECT generation, batch_seq, merkle_root FROM sync_state WHERE project_id = ?`, projectID)
	if err = row.Scan(&generation, &batchSeq, &merkleRoot); err != nil {
		if err == sql.ErrNoRows {
			return 0, 0, "", hashes, nil
		}
		return 0, 0, "", nil, err
	}
	rows, err := s.db.Query(`SELECT path, content_hash FROM file_hashes WHERE project_id = ?`, projectID)
	if err != nil {
		return generation, batchSeq, merkleRoot, hashes, err
	}
	defer rows.Close()
	for rows.Next() {
		var path, hash string
		if err := rows.Scan(&path, &hash); err != nil {
			return generation, batchSeq, merkleRoot, hashes, err
		}
		hashes[path] = hash
	}
	return generation, batchSeq, merkleRoot, hashes, rows.Err()
}

func (s *Store) UpsertFileHash(projectID, path, hash string) error {
	_, err := s.db.Exec(
		`INSERT INTO file_hashes (project_id, path, content_hash) VALUES (?, ?, ?)
		 ON CONFLICT(project_id, path) DO UPDATE SET content_hash=excluded.content_hash`,
		projectID, path, hash,
	)
	return err
}

func (s *Store) DeleteFileHashes(projectID string, paths []string) error {
	for _, path := range paths {
		if _, err := s.db.Exec(`DELETE FROM file_hashes WHERE project_id = ? AND path = ?`, projectID, path); err != nil {
			return err
		}
	}
	return nil
}

func (s *Store) UpsertSymbol(projectID, symbolID, filePath, qname, kind, sigHash string) error {
	_, err := s.db.Exec(
		`INSERT INTO symbols (symbol_id, project_id, file_path, qualified_name, kind, signature_hash)
		 VALUES (?, ?, ?, ?, ?, ?)
		 ON CONFLICT(symbol_id) DO UPDATE SET
		   file_path=excluded.file_path, qualified_name=excluded.qualified_name,
		   kind=excluded.kind, signature_hash=excluded.signature_hash`,
		symbolID, projectID, filePath, qname, kind, sigHash,
	)
	return err
}

func (s *Store) CountSymbols(projectID string) (int, error) {
	var count int
	err := s.db.QueryRow(`SELECT COUNT(*) FROM symbols WHERE project_id = ?`, projectID).Scan(&count)
	return count, err
}
