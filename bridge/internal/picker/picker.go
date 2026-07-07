package picker

import "context"

// Result is returned by an async folder pick job.
type Result struct {
	Status string `json:"status"` // pending, done, cancelled, error
	Path   string `json:"path,omitempty"`
	Error  string `json:"error,omitempty"`
}

// PickFolder opens a native folder picker (blocking). Returns path, cancelled, error.
func PickFolder(ctx context.Context) (path string, cancelled bool, err error) {
	return pickFolderPlatform(ctx)
}
