// Package codescan — gitignore matching for directory scans.
package codescan

import (
	"os"
	"path/filepath"
	"strings"
)

type gitignoreSpec struct {
	patterns []gitignorePattern
}

type gitignorePattern struct {
	negate bool
	parts  []string
	dirOnly bool
}

func loadGitignore(root string) *gitignoreSpec {
	path := filepath.Join(root, ".gitignore")
	data, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	var patterns []gitignorePattern
	for _, line := range strings.Split(string(data), "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		negate := false
		if strings.HasPrefix(line, "!") {
			negate = true
			line = strings.TrimPrefix(line, "!")
		}
		dirOnly := strings.HasSuffix(line, "/")
		line = strings.TrimSuffix(line, "/")
		line = strings.ReplaceAll(line, "\\", "/")
		parts := strings.Split(line, "/")
		patterns = append(patterns, gitignorePattern{
			negate: negate,
			parts:  parts,
			dirOnly: dirOnly,
		})
	}
	if len(patterns) == 0 {
		return nil
	}
	return &gitignoreSpec{patterns: patterns}
}

func (g *gitignoreSpec) match(rel string) bool {
	if g == nil {
		return false
	}
	rel = filepath.ToSlash(rel)
	matched := false
	for _, p := range g.patterns {
		if p.match(rel) {
			if p.negate {
				matched = false
			} else {
				matched = true
			}
		}
	}
	return matched
}

func (p gitignorePattern) match(rel string) bool {
	parts := strings.Split(rel, "/")
	gp := p.parts

	if len(gp) == 1 {
		name := gp[0]
		if strings.Contains(name, "*") {
			return globMatch(name, filepath.Base(rel))
		}
		for _, part := range parts {
			if part == name {
				return true
			}
		}
		return false
	}

	if len(parts) < len(gp) {
		return false
	}
	for i, gpart := range gp {
		if gpart == "**" {
			return true
		}
		if i >= len(parts) {
			return false
		}
		if strings.Contains(gpart, "*") {
			if !globMatch(gpart, parts[i]) {
				return false
			}
		} else if parts[i] != gpart {
			return false
		}
	}
	if p.dirOnly && len(parts) == len(gp) {
		return false
	}
	return true
}

func globMatch(pattern, name string) bool {
	if pattern == "*" {
		return true
	}
	if strings.HasPrefix(pattern, "*.") {
		return strings.HasSuffix(name, strings.TrimPrefix(pattern, "*"))
	}
	return pattern == name
}
