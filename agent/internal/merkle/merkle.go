package merkle

import (
	"crypto/sha256"
	"encoding/hex"
	"sort"
	"strings"
)

func hashText(value string) string {
	sum := sha256.Sum256([]byte(value))
	return hex.EncodeToString(sum[:])
}

func BuildRoot(fileHashes map[string]string) string {
	if len(fileHashes) == 0 {
		return hashText("")
	}

	paths := make([]string, 0, len(fileHashes))
	for path := range fileHashes {
		paths = append(paths, path)
	}
	sort.Strings(paths)

	level := make([]string, 0, len(paths))
	for _, path := range paths {
		level = append(level, hashText(path+":"+fileHashes[path]))
	}

	for len(level) > 1 {
		next := make([]string, 0, (len(level)+1)/2)
		for i := 0; i < len(level); i += 2 {
			left := level[i]
			right := left
			if i+1 < len(level) {
				right = level[i+1]
			}
			next = append(next, hashText(left+right))
		}
		level = next
	}
	return level[0]
}

func JoinPaths(paths []string) string {
	sort.Strings(paths)
	return strings.Join(paths, "\n")
}
