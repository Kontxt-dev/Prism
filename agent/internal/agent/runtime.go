package agent

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/prism-app/prism-agent/internal/api"
	"github.com/prism-app/prism-agent/internal/indexdb"
	"github.com/prism-app/prism-agent/internal/merkle"
	"github.com/prism-app/prism-agent/internal/parsecache"
	"github.com/prism-app/prism-agent/internal/repos"
	"github.com/prism-app/prism-agent/internal/scanner"
	"github.com/prism-app/prism-agent/internal/store"
	"github.com/prism-app/prism-agent/internal/sysinfo"
	"github.com/prism-app/prism-agent/internal/watcher"
)

type Status struct {
	Connected   bool   `json:"connected"`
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
	cfg         store.Config
	client      *api.Client
	indexDB     *indexdb.Store
	parseCache  *parsecache.Dir
	fileWatcher *watcher.Watcher
	status      Status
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
	defer r.mu.Unlock()
	r.cfg.DeviceToken = claim.DeviceToken
	r.cfg.DeviceID = claim.ID
	r.client.SetToken(claim.DeviceToken)
	r.status.Connected = true
	r.status.DeviceID = claim.ID
	r.status.LastMessage = "Connected to Prism"
	_ = store.SaveConfig(r.cfg)
	return claim.ID, nil
}

func (r *Runtime) IsConnected() bool {
	r.mu.RLock()
	defer r.mu.RUnlock()
	return r.cfg.DeviceToken != ""
}

func (r *Runtime) Disconnect() error {
	r.StopDaemon()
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
	return repos.Discover()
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
	go r.daemonLoop()
}

func (r *Runtime) StopDaemon() {
	r.mu.Lock()
	if r.fileWatcher != nil {
		r.fileWatcher.Stop()
		r.fileWatcher = nil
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
	discovered := repos.Discover()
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
		r.setMessage(fmt.Sprintf("Heartbeat error: %v", err))
		return
	}
	r.setMessage("Online — waiting for commands")
	if resp.Command != nil {
		if action, _ := resp.Command["action"].(string); action == "index" {
			projectID, _ := resp.Command["project_id"].(string)
			rootPath, _ := resp.Command["root_path"].(string)
			if projectID != "" && rootPath != "" {
				go r.IndexProject(projectID, rootPath)
			}
		}
	}
	_ = apiURL
}

func (r *Runtime) IndexProject(projectID, rootPath string) error {
	r.mu.Lock()
	r.cfg.ProjectID = projectID
	r.cfg.RootPath = rootPath
	r.status.ProjectID = projectID
	r.status.RootPath = rootPath
	r.status.Indexing = true
	r.status.LastMessage = "Indexing repository…"
	_ = store.SaveConfig(r.cfg)
	r.mu.Unlock()

	err := r.syncProject(projectID, rootPath, "ready_structural")
	if err != nil {
		r.mu.Lock()
		r.status.Indexing = false
		r.status.LastMessage = fmt.Sprintf("Index failed: %v", err)
		r.mu.Unlock()
		return err
	}
	err = r.syncProject(projectID, rootPath, "ready_semantic")
	r.mu.Lock()
	r.status.Indexing = false
	if err != nil {
		r.status.LastMessage = fmt.Sprintf("Semantic pass failed: %v", err)
	} else {
		r.status.LastMessage = "Indexing complete"
		r.status.LastSync = time.Now().Format(time.RFC3339)
	}
	r.mu.Unlock()
	return err
}

func (r *Runtime) syncProject(projectID, rootPath, status string) error {
	scan, err := scanner.Scan(rootPath)
	if err != nil {
		return err
	}
	current := make(map[string]string, len(scan.Files))
	fileUpserts := make([]map[string]any, 0, len(scan.Files))
	fileContents := make([]map[string]any, 0, len(scan.Files))

	var prevGen, prevSeq int
	prevHashes := map[string]string{}
	if r.indexDB != nil {
		prevGen, prevSeq, prevHashes, _ = r.indexDB.LoadSyncState(projectID)
	} else {
		prev, _ := r.loadState(rootPath)
		prevGen, prevSeq, prevHashes = prev.Generation, prev.BatchSeq, prev.Hashes
	}

	remoteHashes, _ := r.client.GetRemoteHashes(projectID)
	hybrid := len(remoteHashes) > 0

	for _, file := range scan.Files {
		current[file.Path] = file.ContentHash
		prevHash, existed := prevHashes[file.Path]
		changed := !existed || prevHash != file.ContentHash

		fileUpserts = append(fileUpserts, map[string]any{
			"path": file.Path, "content_hash": file.ContentHash, "language": file.Language,
		})

		if file.Language == "" {
			continue
		}
		if hybrid {
			remoteHash := remoteHashes[file.Path]
			if remoteHash != "" && remoteHash == file.ContentHash && !changed {
				continue
			}
		} else if !changed && status != "ready_structural" {
			continue
		}

		absPath := filepath.Join(rootPath, filepath.FromSlash(file.Path))
		source, err := os.ReadFile(absPath)
		if err != nil {
			continue
		}
		fileContents = append(fileContents, map[string]any{
			"path": file.Path, "content_hash": file.ContentHash,
			"language": file.Language, "content": string(source),
		})
		if r.indexDB != nil {
			_ = r.indexDB.UpsertFileHash(projectID, file.Path, file.ContentHash)
		}
	}

	deleted := make([]string, 0)
	for path := range prevHashes {
		if _, ok := current[path]; !ok {
			deleted = append(deleted, path)
		}
	}

	generation := prevGen + 1
	if generation < 1 {
		generation = 1
	}
	batchSeq := prevSeq + 1
	if batchSeq < 1 {
		batchSeq = 1
	}

	upserts := map[string]any{"files": fileUpserts, "file_contents": fileContents}
	resp, err := r.client.SendBatch(api.BatchRequest{
		ProjectID: projectID, MerkleRoot: merkle.BuildRoot(current),
		IndexGeneration: generation, BatchSeq: batchSeq, Status: status,
		Upserts: upserts,
		Deletes: map[string]any{"paths": deleted, "symbol_ids": []any{}},
		Renames: []any{}, Vectors: []any{},
	})
	if err != nil {
		return err
	}

	if r.indexDB != nil {
		_ = r.indexDB.SaveSyncState(projectID, rootPath, generation, batchSeq, merkle.BuildRoot(current))
		_ = r.indexDB.DeleteFileHashes(projectID, deleted)
		for path, hash := range current {
			_ = r.indexDB.UpsertFileHash(projectID, path, hash)
		}
	} else {
		prev := projectState{Generation: generation, BatchSeq: batchSeq, Hashes: current}
		_ = r.saveState(rootPath, prev)
	}

	r.mu.Lock()
	r.status.FileCount = resp.FileCount
	r.status.SymbolCount = resp.SymbolCount
	r.mu.Unlock()
	r.startFileWatcher(projectID, rootPath)
	return nil
}

func (r *Runtime) startFileWatcher(projectID, rootPath string) {
	r.mu.Lock()
	if r.fileWatcher != nil {
		r.fileWatcher.Stop()
	}
	r.mu.Unlock()
	fw, err := watcher.New(rootPath, func(root string) {
		_ = r.syncProject(projectID, root, "ready_semantic")
	})
	if err != nil {
		return
	}
	r.mu.Lock()
	r.fileWatcher = fw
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
