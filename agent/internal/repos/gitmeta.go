package repos

import (
	"bufio"
	"os"
	"path/filepath"
	"strings"
)

func readRepoMetadata(root string) (remoteURL, branch string) {
	gitDir := filepath.Join(root, ".git")
	branch = readGitHead(filepath.Join(gitDir, "HEAD"))
	remoteURL = readGitRemoteURL(filepath.Join(gitDir, "config"), "origin")
	return remoteURL, branch
}

func readGitHead(path string) string {
	data, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	head := strings.TrimSpace(string(data))
	const prefix = "ref: refs/heads/"
	if strings.HasPrefix(head, prefix) {
		return strings.TrimPrefix(head, prefix)
	}
	return ""
}

func readGitRemoteURL(configPath, remote string) string {
	file, err := os.Open(configPath)
	if err != nil {
		return ""
	}
	defer file.Close()

	section := `[remote "` + remote + `"]`
	inSection := false
	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if line == "" || strings.HasPrefix(line, "#") || strings.HasPrefix(line, ";") {
			continue
		}
		if strings.HasPrefix(line, "[") {
			inSection = line == section
			continue
		}
		if inSection && strings.HasPrefix(line, "url") {
			_, value, ok := strings.Cut(line, "=")
			if ok {
				return strings.TrimSpace(value)
			}
		}
	}
	return ""
}
