package agent

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/prism-app/prism-agent/internal/api"
	"github.com/prism-app/prism-agent/internal/hashutil"
	"github.com/prism-app/prism-agent/internal/indexdb"
	"github.com/prism-app/prism-agent/internal/merkle"
	"github.com/prism-app/prism-agent/internal/parsecache"
	"github.com/prism-app/prism-agent/internal/repos"
	"github.com/prism-app/prism-agent/internal/scanner"
	"github.com/prism-app/prism-agent/internal/store"
	"github.com/prism-app/prism-agent/internal/sysinfo"
	"github.com/prism-app/prism-agent/internal/watcher"
)

var ErrIndexCancelled = errors.New("index cancelled")
var ErrIndexNoop = errors.New("index noop")

type Status struct {
	Connected   bool   `json:"connected"`
	Online      bool   `json:"online"`
	APIURL      string `json:"api_url"`
	DeviceID    string `json:"device_id,omitempty"`
	ProjectID   string `json:"project_id,omitempty"`
	RootPath    string `json:"root_path,omitempty"`
	LastSync    string `json:"last_sync,omitempty"`
	LastMessage string `json:"last_message,omitempty"`
	Indexing    bool   `json:"indexing"`
	FileCount   int    `json:"file_count"`
	SymbolCount int    `json:"symbol_count"`
}

type Runtime struct {
	mu          sync.RWMutex
	indexMu     sync.Mutex
	cfg         store.Config
	client      *api.Client
	indexDB     *indexdb.Store
	parseCache  *parsecache.Dir
	fileWatchers map[string]*watcher.Watcher
	status      Status
	cancelID    string
	canceling   bool
	stopCh      chan struct{}
	running     bool
}

func NewRuntime() *Runtime {
	cfg, _ := store.LoadConfig()
	db, _ := indexdb.Open()
	home, _ := os.UserHomeDir()
	rt := &Runtime{
		cfg:        cfg,
		client:     api.New(cfg.APIURL, cfg.DeviceToken),
		indexDB:    db,
		parseCache: parsecache.Open(home),
		status: Status{
			APIURL:    cfg.APIURL,
			Connected: cfg.DeviceToken != "",
			DeviceID:  cfg.DeviceID,
			ProjectID: cfg.ProjectID,
			RootPath:  cfg.RootPath,
		},
		stopCh: make(chan struct{}),
	}
	return rt
}

func (r *Runtime) GetStatus() Status {
	r.mu.RLock()
	defer r.mu.RUnlock()
	return r.status
}

func (r *Runtime) GetAPIURL() string {
	r.mu.RLock()
	defer r.mu.RUnlock()
	return r.cfg.APIURL
}

func (r *Runtime) requestCancel(projectID string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.status.Indexing && r.cfg.ProjectID == projectID {
		r.cancelID = projectID
		r.canceling = true
		r.status.LastMessage = "Cancelling index…"
	}
}

func (r *Runtime) isCancelRequested(projectID string) bool {
	r.mu.RLock()
	defer r.mu.RUnlock()
	return r.canceling && r.cancelID == projectID
}

func (r *Runtime) clearCancel(projectID string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.cancelID == projectID {
		r.canceling = false
		r.cancelID = ""
	}
}

func (r *Runtime) SetAPIURL(url string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.cfg.APIURL = strings.TrimRight(strings.TrimSpace(url), "/")
	r.status.APIURL = r.cfg.APIURL
}

func (r *Runtime) SaveAPIURL() error {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.cfg.APIURL == "" {
		return fmt.Errorf("enter your Prism API URL")
	}
	if !strings.HasPrefix(r.cfg.APIURL, "http://") && !strings.HasPrefix(r.cfg.APIURL, "https://") {
		return fmt.Errorf("API URL must start with http:// or https://")
	}
	if err := store.SaveConfig(r.cfg); err != nil {
		return err
	}
	token := r.cfg.DeviceToken
	r.client = api.New(r.cfg.APIURL, token)
	r.status.APIURL = r.cfg.APIURL
	r.status.LastMessage = "API URL saved"
	return nil
}

func (r *Runtime) RunInBackground() bool {
	r.mu.RLock()
	defer r.mu.RUnlock()
	return r.cfg.RunInBackground
}

func (r *Runtime) SetRunInBackground(enabled bool) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.cfg.RunInBackground = enabled
	return store.SaveConfig(r.cfg)
}

func (r *Runtime) Pair(code string) (string, error) {
	info := sysinfo.Collect(api.Version)
	sysMap := map[string]any{
		"os": info.OS, "arch": info.Arch, "hostname": info.Hostname,
		"username": info.Username, "cpus": info.CPUs, "home_dir": info.HomeDir,
	}
	claim, err := r.client.ClaimPairing(r.cfg.APIURL, api.ClaimRequest{
		Code: code, Hostname: info.Hostname, AgentVersion: api.Version, SystemInfo: sysMap,
	})
	if err != nil {
		return "", err
	}
	r.mu.Lock()
	r.cfg.DeviceToken = claim.DeviceToken
	r.cfg.DeviceID = claim.ID
	r.client.SetToken(claim.DeviceToken)
	r.status.Connected = true
	r.status.Online = false
	r.status.DeviceID = claim.ID
	r.status.LastMessage = "Connected to Prism"
	deviceID := claim.ID
	_ = store.SaveConfig(r.cfg)
	r.mu.Unlock()

	repos.InvalidateCache()
	r.StartDaemon()
	return deviceID, nil
}

func (r *Runtime) IsConnected() bool {
	r.mu.RLock()
	defer r.mu.RUnlock()
	return r.cfg.DeviceToken != ""
}

func (r *Runtime) Disconnect() error {
	r.StopDaemon()
	repos.InvalidateCache()
	r.mu.Lock()
	defer r.mu.Unlock()
	r.cfg.DeviceToken = ""
	r.cfg.DeviceID = ""
	r.cfg.ProjectID = ""
	r.cfg.RootPath = ""
	r.status = Status{APIURL: r.cfg.APIURL, LastMessage: "Disconnected"}
	return store.SaveConfig(r.cfg)
}

func (r *Runtime) DiscoverRepos() []repos.Repo {
	return mergeManualRepos(repos.DiscoverFresh(), r.manualRepoPaths())
}

func (r *Runtime) manualRepoPaths() []string {
	r.mu.RLock()
	defer r.mu.RUnlock()
	return append([]string(nil), r.cfg.ManualRepos...)
}

// AddManualRepo registers a user-picked folder (outside the auto-discovery
// scan roots) so it's reported in the next heartbeat's repo list, same as
// any auto-discovered repo.
func (r *Runtime) AddManualRepo(path string) (repos.Repo, error) {
	repo, err := repos.Describe(path)
	if err != nil {
		return repos.Repo{}, err
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	for _, existing := range r.cfg.ManualRepos {
		if existing == repo.Path {
			return repo, nil
		}
	}
	r.cfg.ManualRepos = append(r.cfg.ManualRepos, repo.Path)
	_ = store.SaveConfig(r.cfg)
	return repo, nil
}

// RemoveManualRepo drops a previously-added manual repo. It only stops the
// agent from reporting it; any project already created from it on the
// backend is unaffected.
func (r *Runtime) RemoveManualRepo(path string) error {
	clean := filepath.Clean(strings.TrimSpace(path))
	r.mu.Lock()
	defer r.mu.Unlock()
	out := r.cfg.ManualRepos[:0]
	for _, existing := range r.cfg.ManualRepos {
		if existing != clean {
			out = append(out, existing)
		}
	}
	r.cfg.ManualRepos = out
	return store.SaveConfig(r.cfg)
}

// ListManualRepos re-describes each saved manual path (picking up branch/
// remote changes) and silently drops paths that no longer exist.
func (r *Runtime) ListManualRepos() []repos.Repo {
	paths := r.manualRepoPaths()
	out := make([]repos.Repo, 0, len(paths))
	for _, p := range paths {
		if repo, err := repos.Describe(p); err == nil {
			out = append(out, repo)
		}
	}
	return out
}

func mergeManualRepos(discovered []repos.Repo, manualPaths []string) []repos.Repo {
	if len(manualPaths) == 0 {
		return discovered
	}
	seen := make(map[string]struct{}, len(discovered))
	for _, r := range discovered {
		seen[r.Path] = struct{}{}
	}
	out := discovered
	for _, p := range manualPaths {
		if _, ok := seen[p]; ok {
			continue
		}
		repo, err := repos.Describe(p)
		if err != nil {
			continue
		}
		seen[repo.Path] = struct{}{}
		out = append(out, repo)
	}
	return out
}

func (r *Runtime) StartDaemon() {
	r.mu.Lock()
	if r.running {
		r.mu.Unlock()
		return
	}
	r.running = true
	r.stopCh = make(chan struct{})
	r.mu.Unlock()
	r.restoreFileWatchers()
	go r.daemonLoop()
	go r.wsLoop()
}

func (r *Runtime) restoreFileWatchers() {
	if r.indexDB == nil {
		return
	}
	projects, err := r.indexDB.ListSyncedProjects()
	if err != nil {
		r.setMessage(fmt.Sprintf("Watcher restore failed: %v", err))
		return
	}
	live := make([]indexdb.SyncedProject, 0, len(projects))
	for _, p := range projects {
		if p.ProjectID == "" || p.RootPath == "" {
			continue
		}
		if _, err := os.Stat(p.RootPath); err != nil {
			continue
		}
		r.startFileWatcher(p.ProjectID, p.RootPath)
		live = append(live, p)
	}
	if len(live) == 0 {
		return
	}
	r.setMessage(fmt.Sprintf("Watching %d project(s) for changes", len(live)))
	go r.catchUpSync(live)
}

func (r *Runtime) catchUpSync(projects []indexdb.SyncedProject) {
	for _, p := range projects {
		select {
		case <-r.stopCh:
			return
		default:
		}
		r.indexMu.Lock()
		r.syncAndReport(p.ProjectID, p.RootPath)
		r.indexMu.Unlock()
	}
}

func (r *Runtime) StopDaemon() {
	r.mu.Lock()
	for id, fw := range r.fileWatchers {
		fw.Stop()
		delete(r.fileWatchers, id)
	}
	if !r.running {
		r.mu.Unlock()
		return
	}
	close(r.stopCh)
	r.running = false
	r.mu.Unlock()
}

func (r *Runtime) daemonLoop() {
	ticker := time.NewTicker(15 * time.Second)
	defer ticker.Stop()
	r.heartbeatOnce()
	for {
		select {
		case <-r.stopCh:
			return
		case <-ticker.C:
			r.heartbeatOnce()
		}
	}
}

func (r *Runtime) heartbeatOnce() {
	r.mu.RLock()
	token := r.cfg.DeviceToken
	if token == "" {
		r.mu.RUnlock()
		return
	}
	apiURL := r.cfg.APIURL
	r.mu.RUnlock()

	info := sysinfo.Collect(api.Version)
	discovered := mergeManualRepos(repos.Discover(), r.manualRepoPaths())
	repoPayload := make([]map[string]any, 0, len(discovered))
	for _, repo := range discovered {
		repoPayload = append(repoPayload, map[string]any{
			"path": repo.Path, "name": repo.Name,
			"remote_url": repo.RemoteURL, "branch": repo.Branch,
		})
	}
	sysMap := map[string]any{
		"os": info.OS, "arch": info.Arch, "hostname": info.Hostname,
		"username": info.Username, "cpus": info.CPUs, "home_dir": info.HomeDir,
	}
	resp, err := r.client.Heartbeat(api.HeartbeatRequest{
		AgentVersion: api.Version, SystemInfo: sysMap, Repos: repoPayload,
	})
	if err != nil {
		r.mu.Lock()
		r.status.Online = false
		r.mu.Unlock()
		r.setMessage(fmt.Sprintf("Heartbeat error: %v", err))
		return
	}
	r.mu.Lock()
	r.status.Online = true
	r.mu.Unlock()
	r.setMessage("Online — waiting for commands")
	if resp.Command != nil {
		if action, _ := resp.Command["action"].(string); action == "index" {
			projectID, _ := resp.Command["project_id"].(string)
			rootPath, _ := resp.Command["root_path"].(string)
			if projectID != "" && rootPath != "" {
				go r.IndexProject(projectID, rootPath)
			}
		} else if action == "cancel_index" {
			projectID, _ := resp.Command["project_id"].(string)
			if projectID != "" {
				r.requestCancel(projectID)
			}
		}
	}
	_ = apiURL
}

func (r *Runtime) IndexProject(projectID, rootPath string) error {
	r.indexMu.Lock()
	defer r.indexMu.Unlock()

	r.mu.Lock()
	r.cfg.ProjectID = projectID
	r.cfg.RootPath = rootPath
	r.status.ProjectID = projectID
	r.status.RootPath = rootPath
	r.status.Indexing = true
	r.status.LastMessage = "Indexing repository…"
	r.cancelID = projectID
	r.canceling = false
	_ = store.SaveConfig(r.cfg)
	r.mu.Unlock()

	generation, merkleRoot, batchSeq, current, deleted, err := r.syncProject(
		projectID,
		rootPath,
		"ready_structural",
	)
	if err != nil {
		if err == ErrIndexNoop {
			r.startFileWatcher(projectID, rootPath)
			r.mu.Lock()
			r.status.Indexing = false
			r.status.LastMessage = "No changes detected"
			r.status.LastSync = time.Now().Format(time.RFC3339)
			r.mu.Unlock()
			r.clearCancel(projectID)
			return nil
		}
		if err == ErrIndexCancelled {
			r.mu.Lock()
			r.status.Indexing = false
			r.status.LastMessage = "Indexing cancelled"
			r.mu.Unlock()
			r.clearCancel(projectID)
			return nil
		}
		_ = r.client.ReportIndexFailure(projectID, err.Error())
		r.mu.Lock()
		r.status.Indexing = false
		r.status.LastMessage = fmt.Sprintf("Index failed: %v", err)
		r.mu.Unlock()
		r.clearCancel(projectID)
		return err
	}
	if err := r.client.ReportIndexComplete(projectID, generation, merkleRoot, batchSeq); err != nil {
		_ = r.client.ReportIndexFailure(projectID, err.Error())
		r.mu.Lock()
		r.status.Indexing = false
		r.status.LastMessage = fmt.Sprintf("Index complete failed: %v", err)
		r.mu.Unlock()
		r.clearCancel(projectID)
		return err
	}
	r.commitSyncState(projectID, rootPath, generation, batchSeq, merkleRoot, current, deleted)
	r.startFileWatcher(projectID, rootPath)
	r.mu.Lock()
	r.status.Indexing = false
	r.status.LastMessage = "Upload complete — enriching on server"
	r.status.LastSync = time.Now().Format(time.RFC3339)
	r.mu.Unlock()
	r.clearCancel(projectID)
	return nil
}

func (r *Runtime) syncProject(
	projectID,
	rootPath,
	status string,
) (int, string, int, map[string]string, []string, error) {
	scan, err := scanner.Scan(rootPath)
	if err != nil {
		return 0, "", 0, nil, nil, err
	}
	current := make(map[string]string, len(scan.Files))
	fileUpserts := make([]map[string]any, 0, len(scan.Files))
	fileContents := make([]map[string]any, 0, len(scan.Files))
	contentByPath := make(map[string]map[string]any, len(scan.Files))

	var prevGen, prevSeq int
	var prevMerkle string
	prevHashes := map[string]string{}
	if r.indexDB != nil {
		prevGen, prevSeq, prevMerkle, prevHashes, _ = r.indexDB.LoadSyncState(projectID)
	} else {
		prev, _ := r.loadState(rootPath)
		prevGen, prevSeq, prevMerkle, prevHashes = prev.Generation, prev.BatchSeq, prev.MerkleRoot, prev.Hashes
	}

	remoteHashes, _ := r.client.GetRemoteHashes(projectID)
	hybrid := len(remoteHashes) > 0

	for _, file := range scan.Files {
		if r.isCancelRequested(projectID) {
			return 0, "", 0, nil, nil, ErrIndexCancelled
		}
		current[file.Path] = file.ContentHash
		prevHash, existed := prevHashes[file.Path]
		changed := !existed || prevHash != file.ContentHash

		if !changed {
			continue
		}
		if hybrid {
			remoteHash := remoteHashes[file.Path]
			if !existed && remoteHash != "" && remoteHash == file.ContentHash {
				continue
			}
		}

		fileUpserts = append(fileUpserts, map[string]any{
			"path": file.Path, "content_hash": file.ContentHash, "language": file.Language,
		})

		if file.Language == "" {
			continue
		}

		absPath := filepath.Join(rootPath, filepath.FromSlash(file.Path))
		source, err := os.ReadFile(absPath)
		if err != nil {
			continue
		}
		normalized := hashutil.NormalizeNewlines(source)
		fileContents = append(fileContents, map[string]any{
			"path": file.Path, "content_hash": file.ContentHash,
			"language": file.Language, "content": string(normalized),
		})
		contentByPath[file.Path] = map[string]any{
			"path": file.Path, "content_hash": file.ContentHash,
			"language": file.Language, "content": string(normalized),
		}
	}

	deleted := make([]string, 0)
	for path := range prevHashes {
		if r.isCancelRequested(projectID) {
			return 0, "", 0, nil, nil, ErrIndexCancelled
		}
		if _, ok := current[path]; !ok {
			deleted = append(deleted, path)
		}
	}

	const maxBatchFiles = 25
	const maxBatchBytes = 2 * 1024 * 1024
	merkleRoot := merkle.BuildRoot(current)
	unchanged := prevMerkle != "" && prevMerkle == merkleRoot && len(deleted) == 0
	matchesRemoteBaseline := hybrid && prevMerkle == "" && len(fileUpserts) == 0 && len(deleted) == 0
	if unchanged || matchesRemoteBaseline {
		if r.indexDB != nil {
			_ = r.indexDB.SaveSyncState(projectID, rootPath, prevGen, prevSeq, merkleRoot)
			for path, hash := range current {
				_ = r.indexDB.UpsertFileHash(projectID, path, hash)
			}
		} else {
			prev := projectState{
				Generation: prevGen,
				BatchSeq:   prevSeq,
				MerkleRoot: merkleRoot,
				Hashes:     current,
			}
			_ = r.saveState(rootPath, prev)
		}
		return prevGen, merkleRoot, prevSeq, nil, nil, ErrIndexNoop
	}

	generation := prevGen + 1
	if generation < 1 {
		generation = 1
	}
	batchSeq := prevSeq + 1
	if batchSeq < 1 {
		batchSeq = 1
	}

	type batchChunk struct {
		files       []map[string]any
		contents    []map[string]any
		contentSize int
	}

	chunks := make([]batchChunk, 0)
	cur := batchChunk{}
	for _, upsert := range fileUpserts {
		path, _ := upsert["path"].(string)
		content := contentByPath[path]
		contentSize := 0
		if content != nil {
			if raw, ok := content["content"].(string); ok {
				contentSize = len(raw)
			}
		}
		if len(cur.files) >= maxBatchFiles || (cur.contentSize+contentSize > maxBatchBytes && len(cur.files) > 0) {
			chunks = append(chunks, cur)
			cur = batchChunk{}
		}
		cur.files = append(cur.files, upsert)
		if content != nil {
			cur.contents = append(cur.contents, content)
			cur.contentSize += contentSize
		}
	}
	if len(cur.files) > 0 {
		chunks = append(chunks, cur)
	}
	if len(chunks) == 0 {
		chunks = append(chunks, batchChunk{files: fileUpserts, contents: fileContents})
	}

	lastSeq := batchSeq
	var lastResp *api.BatchResponse
	for i, chunk := range chunks {
		if r.isCancelRequested(projectID) {
			return 0, "", 0, nil, nil, ErrIndexCancelled
		}
		hasMore := i < len(chunks)-1
		upserts := map[string]any{"files": chunk.files, "file_contents": chunk.contents}
		req := api.BatchRequest{
			ProjectID: projectID, MerkleRoot: merkleRoot,
			IndexGeneration: generation, BatchSeq: lastSeq, Status: status,
			HasMore: hasMore,
			Upserts: upserts,
			Deletes: map[string]any{"paths": deleted, "symbol_ids": []any{}},
			Renames: []any{}, Vectors: []any{},
		}
		resp, err := r.client.SendBatch(req)
		if err != nil {
			return 0, "", 0, nil, nil, err
		}
		lastResp = resp
		lastSeq++
	}
	lastSeq--

	if lastResp != nil {
		r.mu.Lock()
		r.status.FileCount = lastResp.FileCount
		r.status.SymbolCount = lastResp.SymbolCount
		r.mu.Unlock()
	}
	return generation, merkleRoot, lastSeq, current, deleted, nil
}

func (r *Runtime) commitSyncState(
	projectID,
	rootPath string,
	generation,
	batchSeq int,
	merkleRoot string,
	current map[string]string,
	deleted []string,
) {
	if current == nil {
		return
	}
	if r.indexDB != nil {
		_ = r.indexDB.SaveSyncState(projectID, rootPath, generation, batchSeq, merkleRoot)
		_ = r.indexDB.DeleteFileHashes(projectID, deleted)
		for path, hash := range current {
			_ = r.indexDB.UpsertFileHash(projectID, path, hash)
		}
		return
	}
	prev := projectState{Generation: generation, BatchSeq: batchSeq, MerkleRoot: merkleRoot, Hashes: current}
	_ = r.saveState(rootPath, prev)
}

func (r *Runtime) syncAndReport(projectID, rootPath string) {
	gen, merkle, batchSeq, current, deleted, syncErr := r.syncProject(
		projectID,
		rootPath,
		"ready_structural",
	)
	if syncErr != nil {
		if syncErr == ErrIndexNoop || syncErr == ErrIndexCancelled {
			return
		}
		_ = r.client.ReportIndexFailure(projectID, syncErr.Error())
		return
	}
	if err := r.client.ReportIndexComplete(projectID, gen, merkle, batchSeq); err != nil {
		_ = r.client.ReportIndexFailure(projectID, err.Error())
		return
	}
	r.commitSyncState(projectID, rootPath, gen, batchSeq, merkle, current, deleted)
}

func (r *Runtime) startFileWatcher(projectID, rootPath string) {
	r.mu.Lock()
	if r.fileWatchers == nil {
		r.fileWatchers = make(map[string]*watcher.Watcher)
	}
	if existing := r.fileWatchers[projectID]; existing != nil {
		existing.Stop()
		delete(r.fileWatchers, projectID)
	}
	r.mu.Unlock()
	fw, err := watcher.New(rootPath, func(root string) {
		if !r.indexMu.TryLock() {
			return
		}
		defer r.indexMu.Unlock()
		r.syncAndReport(projectID, root)
	})
	if err != nil {
		return
	}
	r.mu.Lock()
	if r.fileWatchers == nil {
		r.fileWatchers = make(map[string]*watcher.Watcher)
	}
	r.fileWatchers[projectID] = fw
	r.mu.Unlock()
	_ = fw.Start()
}

func (r *Runtime) setMessage(msg string) {
	r.mu.Lock()
	r.status.LastMessage = msg
	r.mu.Unlock()
}

type projectState struct {
	Generation int               `json:"generation"`
	BatchSeq   int               `json:"batch_seq"`
	MerkleRoot string            `json:"merkle_root,omitempty"`
	Hashes     map[string]string `json:"hashes"`
}

func (r *Runtime) statePath(rootPath string) string {
	return filepath.Join(rootPath, ".prism", "agent-state.json")
}

func (r *Runtime) loadState(rootPath string) (projectState, error) {
	data, err := os.ReadFile(r.statePath(rootPath))
	if err != nil {
		if os.IsNotExist(err) {
			return projectState{Hashes: map[string]string{}}, nil
		}
		return projectState{}, err
	}
	var loaded projectState
	if err := json.Unmarshal(data, &loaded); err != nil {
		return projectState{}, err
	}
	if loaded.Hashes == nil {
		loaded.Hashes = map[string]string{}
	}
	return loaded, nil
}

func (r *Runtime) saveState(rootPath string, value projectState) error {
	path := r.statePath(rootPath)
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	data, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o644)
}

// Legacy CLI support
type Config struct {
	APIURL      string
	DeviceToken string
	ProjectID   string
	RootPath    string
	Watch       bool
}

func New(cfg Config) *Runtime {
	rt := NewRuntime()
	rt.cfg.APIURL = cfg.APIURL
	rt.cfg.DeviceToken = cfg.DeviceToken
	rt.cfg.ProjectID = cfg.ProjectID
	rt.cfg.RootPath = cfg.RootPath
	rt.client = api.New(cfg.APIURL, cfg.DeviceToken)
	rt.status.Connected = cfg.DeviceToken != ""
	return rt
}

func (r *Runtime) Run() error {
	if r.cfg.ProjectID == "" || r.cfg.RootPath == "" {
		r.StartDaemon()
		select {}
	}
	return r.IndexProject(r.cfg.ProjectID, r.cfg.RootPath)
}
