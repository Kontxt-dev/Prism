// Package cursorrecent reads recently opened Cursor/VS Code workspace folders from local app data.
package cursorrecent

import (
	"encoding/json"
	"io/fs"
	"net/url"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"time"
)

// Entry is a recently opened project folder on the host machine.
type Entry struct {
	Name       string    `json:"name"`
	Path       string    `json:"path"`
	LastOpened time.Time `json:"last_opened"`
}

// List returns recent workspace folders, optionally filtered by query (case-insensitive).
func List(query string) ([]Entry, error) {
	userData, err := cursorUserDataDir()
	if err != nil {
		return nil, err
	}
	return listInUserData(userData, query)
}

func listInUserData(userData, query string) ([]Entry, error) {
	byPath := map[string]Entry{}

	add := func(path string, lastOpened time.Time) {
		path = normalizePath(path)
		if path == "" {
			return
		}
		info, statErr := os.Stat(path)
		if statErr != nil || !info.IsDir() {
			return
		}
		if lastOpened.IsZero() {
			lastOpened = info.ModTime()
		}
		name := filepath.Base(path)
		if existing, ok := byPath[path]; ok {
			if lastOpened.After(existing.LastOpened) {
				byPath[path] = Entry{Name: name, Path: path, LastOpened: lastOpened}
			}
			return
		}
		byPath[path] = Entry{Name: name, Path: path, LastOpened: lastOpened}
	}

	scanWorkspaceStorage(filepath.Join(userData, "User", "workspaceStorage"), add)
	scanStorageJSON(filepath.Join(userData, "User", "globalStorage", "storage.json"), add)

	entries := make([]Entry, 0, len(byPath))
	for _, e := range byPath {
		entries = append(entries, e)
	}
	sort.Slice(entries, func(i, j int) bool {
		return entries[i].LastOpened.After(entries[j].LastOpened)
	})

	query = strings.TrimSpace(strings.ToLower(query))
	if query != "" {
		filtered := entries[:0]
		for _, e := range entries {
			if strings.Contains(strings.ToLower(e.Name), query) ||
				strings.Contains(strings.ToLower(e.Path), query) {
				filtered = append(filtered, e)
			}
		}
		entries = filtered
	}

	if len(entries) > 50 {
		entries = entries[:50]
	}
	return entries, nil
}

func cursorUserDataDir() (string, error) {
	candidates := cursorUserDataCandidates()
	for _, dir := range candidates {
		if dir == "" {
			continue
		}
		if info, err := os.Stat(dir); err == nil && info.IsDir() {
			return dir, nil
		}
	}
	return "", os.ErrNotExist
}

func cursorUserDataCandidates() []string {
	switch runtime.GOOS {
	case "windows":
		appData := os.Getenv("APPDATA")
		if appData == "" {
			return nil
		}
		return []string{
			filepath.Join(appData, "Cursor"),
			filepath.Join(appData, "Code"),
		}
	case "darwin":
		home, err := os.UserHomeDir()
		if err != nil {
			return nil
		}
		return []string{
			filepath.Join(home, "Library", "Application Support", "Cursor"),
			filepath.Join(home, "Library", "Application Support", "Code"),
		}
	default:
		home, err := os.UserHomeDir()
		if err != nil {
			return nil
		}
		return []string{
			filepath.Join(home, ".config", "Cursor"),
			filepath.Join(home, ".config", "Code"),
		}
	}
}

func scanWorkspaceStorage(root string, add func(string, time.Time)) {
	_ = filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.Name() != "workspace.json" {
			return nil
		}
		data, readErr := os.ReadFile(path)
		if readErr != nil {
			return nil
		}
		var doc struct {
			Folder string `json:"folder"`
		}
		if json.Unmarshal(data, &doc) != nil || doc.Folder == "" {
			return nil
		}
		info, statErr := os.Stat(path)
		lastOpened := time.Time{}
		if statErr == nil {
			lastOpened = info.ModTime()
		}
		add(fileURIToPath(doc.Folder), lastOpened)
		return nil
	})
}

func scanStorageJSON(path string, add func(string, time.Time)) {
	data, err := os.ReadFile(path)
	if err != nil {
		return
	}
	var doc map[string]json.RawMessage
	if json.Unmarshal(data, &doc) != nil {
		return
	}

	var backup struct {
		Folders []struct {
			FolderURI string `json:"folderUri"`
		} `json:"folders"`
	}
	if raw, ok := doc["backupWorkspaces"]; ok {
		_ = json.Unmarshal(raw, &backup)
		for _, f := range backup.Folders {
			add(fileURIToPath(f.FolderURI), time.Time{})
		}
	}

	var windowsState struct {
		LastActiveWindow struct {
			Folder string `json:"folder"`
		} `json:"lastActiveWindow"`
	}
	if raw, ok := doc["windowsState"]; ok {
		_ = json.Unmarshal(raw, &windowsState)
		add(fileURIToPath(windowsState.LastActiveWindow.Folder), time.Now())
	}
}

func fileURIToPath(raw string) string {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return ""
	}
	if strings.HasPrefix(raw, "file://") {
		raw = strings.TrimPrefix(raw, "file://")
		if strings.HasPrefix(raw, "/") && len(raw) >= 3 && raw[2] == ':' {
			raw = raw[1:]
		}
		decoded, err := url.PathUnescape(raw)
		if err != nil {
			return normalizePath(raw)
		}
		return normalizePath(decoded)
	}
	return normalizePath(raw)
}

func normalizePath(path string) string {
	path = strings.TrimSpace(path)
	if path == "" {
		return ""
	}
	if strings.HasPrefix(path, "/") && len(path) >= 3 && path[2] == ':' {
		path = path[1:]
	}
	return filepath.Clean(path)
}
