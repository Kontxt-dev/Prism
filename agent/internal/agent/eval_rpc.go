package agent

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/prism-app/prism-agent/internal/scanner"
)

var evalAllowlistBins = map[string]struct{}{
	"go": {}, "python": {}, "python3": {}, "pytest": {},
	"node": {}, "npm": {}, "npx": {}, "pnpm": {}, "yarn": {},
	"cargo": {}, "rustc": {}, "tsc": {}, "mypy": {}, "java": {},
}

const evalStdioCap = 64 * 1024

type evalProjectParams struct {
	ProjectID string `json:"project_id"`
}

type evalRunResult struct {
	OK         bool
	TimedOut   bool
	Skipped    bool
	Kind       string
	ExitCode   int
	Stdout     string
	Stderr     string
	EmptySuite bool
	Hint       string
}

func evalTruncate(s string) string {
	if len(s) <= evalStdioCap {
		return s
	}
	return s[:evalStdioCap]
}

func evalAllowlisted(bin string) bool {
	base := filepath.Base(bin)
	base = strings.TrimSuffix(base, ".exe")
	base = strings.TrimSuffix(base, ".cmd")
	_, ok := evalAllowlistBins[base]
	return ok
}

func isLoopbackHost(host string) bool {
	host = strings.Trim(host, "[]")
	if strings.EqualFold(host, "localhost") {
		return true
	}
	ip := net.ParseIP(host)
	if ip == nil {
		return false
	}
	return ip.IsLoopback()
}

func evalTimeoutSec(sec, def int) time.Duration {
	if sec <= 0 {
		sec = def
	}
	if sec > 600 {
		sec = 600
	}
	return time.Duration(sec) * time.Second
}

func evalHasLinePrefix(text, prefix string) bool {
	for _, line := range strings.Split(text, "\n") {
		if strings.HasPrefix(strings.TrimSpace(line), prefix) {
			return true
		}
	}
	return false
}

func evalClassify(ctx context.Context, err error, race bool, stderr string, code int) (kind string, timedOut, skipped, ok bool) {
	if ctx.Err() == context.DeadlineExceeded {
		return "timeout", true, false, false
	}
	if err == nil {
		return "ok", false, false, true
	}
	var execErr *exec.Error
	if errors.As(err, &execErr) {
		return "skipped", false, true, false
	}
	if code == 137 {
		return "oom", false, false, false
	}
	if race && evalHasLinePrefix(stderr, "WARNING: DATA RACE") {
		return "race", false, false, false
	}
	if evalHasLinePrefix(stderr, "WARNING: ThreadSanitizer:") {
		return "sanitizer", false, false, false
	}
	if evalHasLinePrefix(stderr, "==ERROR: AddressSanitizer:") || evalHasLinePrefix(stderr, "ERROR: AddressSanitizer:") {
		return "sanitizer", false, false, false
	}
	return "fail", false, false, false
}

func evalRunCmd(ctx context.Context, dir, bin string, argv []string, race bool) evalRunResult {
	out := evalRunResult{Kind: "skipped", Skipped: true, OK: true}
	if bin == "" {
		return out
	}
	cmd := exec.CommandContext(ctx, bin, argv...)
	cmd.Dir = dir
	var stdout, stderr bytes.Buffer
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr
	err := cmd.Run()
	code := 0
	if err != nil {
		var ee *exec.ExitError
		if errors.As(err, &ee) {
			code = ee.ExitCode()
		}
	}
	out.Stdout = evalTruncate(stdout.String())
	out.Stderr = evalTruncate(stderr.String())
	out.ExitCode = code
	kind, timedOut, skipped, ok := evalClassify(ctx, err, race, out.Stderr, code)
	out.Kind = kind
	out.TimedOut = timedOut
	out.Skipped = skipped
	out.OK = ok
	return out
}

func (r evalRunResult) Map() map[string]any {
	return map[string]any{
		"ok":          r.OK,
		"timed_out":   r.TimedOut,
		"skipped":     r.Skipped,
		"kind":        r.Kind,
		"exit_code":   r.ExitCode,
		"stdout":      r.Stdout,
		"stderr":      r.Stderr,
		"empty_suite": r.EmptySuite,
		"hint":        r.Hint,
	}
}

func (r *Runtime) handleGitChangedFiles(raw json.RawMessage) (any, error) {
	var params struct {
		ProjectID  string `json:"project_id"`
		BaseRef    string `json:"base_ref"`
		OriginHead bool   `json:"origin_head"`
	}
	if err := json.Unmarshal(raw, &params); err != nil {
		return nil, err
	}
	root, err := r.resolveProjectRoot(params.ProjectID)
	if err != nil {
		return nil, err
	}
	if params.OriginHead {
		out, _ := exec.Command("git", "-C", root, "symbolic-ref", "refs/remotes/origin/HEAD").Output()
		ref := strings.TrimSpace(string(out))
		ref = strings.TrimPrefix(ref, "refs/remotes/origin/")
		return map[string]any{"origin_head": ref, "paths": []string{}}, nil
	}
	base := strings.TrimSpace(params.BaseRef)
	if base == "" {
		base = "HEAD"
	}
	if strings.Contains(base, "..") || strings.ContainsAny(base, ";|&") {
		return nil, fmt.Errorf("invalid base_ref")
	}
	out, err := exec.Command("git", "-C", root, "diff", "--name-only", base).Output()
	if err != nil {
		out, err = exec.Command("git", "-C", root, "diff", "--name-only").Output()
		if err != nil {
			return nil, fmt.Errorf("git diff: %w", err)
		}
	}
	cached, _ := exec.Command("git", "-C", root, "diff", "--name-only", "--cached", base).Output()
	untracked, _ := exec.Command("git", "-C", root, "ls-files", "--others", "--exclude-standard").Output()
	seen := map[string]struct{}{}
	paths := make([]string, 0, 16)
	for _, blob := range [][]byte{out, cached, untracked} {
		for _, line := range strings.Split(string(blob), "\n") {
			rel := strings.TrimSpace(line)
			if rel == "" {
				continue
			}
			rel = filepath.ToSlash(rel)
			if _, err := scanner.IsAllowedPath(root, rel); err != nil {
				continue
			}
			if _, ok := seen[rel]; ok {
				continue
			}
			seen[rel] = struct{}{}
			paths = append(paths, rel)
		}
	}
	head, _ := exec.Command("git", "-C", root, "rev-parse", "--abbrev-ref", "HEAD").Output()
	unified, _ := exec.Command("git", "-C", root, "diff", "-U0", base).Output()
	unifiedCached, _ := exec.Command("git", "-C", root, "diff", "-U0", "--cached", base).Output()
	hunks := evalParseDiffHunks(root, string(unified)+"\n"+string(unifiedCached))
	return map[string]any{
		"paths":    paths,
		"head_ref": strings.TrimSpace(string(head)),
		"hunks":    hunks,
	}, nil
}

func (r *Runtime) handleRunTests(raw json.RawMessage) (any, error) {
	var params struct {
		ProjectID   string `json:"project_id"`
		CollectOnly bool   `json:"collect_only"`
		Race        bool   `json:"race"`
		TimeoutSec  int    `json:"timeout_sec"`
	}
	if err := json.Unmarshal(raw, &params); err != nil {
		return nil, err
	}
	root, err := r.resolveProjectRoot(params.ProjectID)
	if err != nil {
		return nil, err
	}
	def := 120
	if params.CollectOnly {
		def = 30
	}
	bin, argv, hint := evalTestCommand(root, params.CollectOnly, params.Race)
	if bin == "" {
		return evalRunResult{OK: true, Skipped: true, Kind: "skipped", Hint: hint}.Map(), nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), evalTimeoutSec(params.TimeoutSec, def))
	defer cancel()
	res := evalRunCmd(ctx, root, bin, argv, params.Race && !params.CollectOnly)
	res.Hint = hint
	if hint == "pytest" && (res.ExitCode == 5 || evalPytestNoTests(res.Stdout+"\n"+res.Stderr)) {
		res.EmptySuite = true
	}
	if hint == "go" && res.OK && evalGoNoTests(res.Stdout) {
		res.EmptySuite = true
	}
	out := res.Map()
	collected := []string{}
	names := []string{}
	if params.CollectOnly {
		if hint == "go" {
			names = evalParseGoNames(res.Stdout)
		} else {
			collected = evalParseCollected(root, res.Stdout, hint)
		}
	}
	out["collected"] = collected
	out["collected_names"] = names
	if params.CollectOnly && hint != "go" && len(collected) == 0 {
		out["empty_suite"] = true
		res.EmptySuite = true
	}
	if params.CollectOnly && hint == "go" && len(names) == 0 {
		out["empty_suite"] = true
	}
	return out, nil
}

func evalTestCommand(root string, collectOnly, race bool) (string, []string, string) {
	if _, err := os.Stat(filepath.Join(root, "go.mod")); err == nil && evalAllowlisted("go") {
		if collectOnly {
			return "go", []string{"test", "./...", "-list", "."}, "go"
		}
		argv := []string{"test", "./..."}
		if race {
			argv = []string{"test", "-race", "./..."}
		}
		return "go", argv, "go"
	}
	if _, err := os.Stat(filepath.Join(root, "pytest.ini")); err == nil && evalAllowlisted("pytest") {
		if collectOnly {
			return "pytest", []string{"--collect-only", "-q"}, "pytest"
		}
		return "pytest", []string{"-q"}, "pytest"
	}
	if _, err := os.Stat(filepath.Join(root, "pyproject.toml")); err == nil && evalAllowlisted("pytest") {
		if collectOnly {
			return "pytest", []string{"--collect-only", "-q"}, "pytest"
		}
		return "pytest", []string{"-q"}, "pytest"
	}
	pkg := filepath.Join(root, "package.json")
	if data, err := os.ReadFile(pkg); err == nil {
		var doc map[string]any
		if json.Unmarshal(data, &doc) == nil {
			scripts, _ := doc["scripts"].(map[string]any)
			if scripts != nil && evalAllowlisted("npm") {
				if collectOnly {
					if _, ok := scripts["listTests"]; ok {
						return "npm", []string{"run", "listTests"}, "npm"
					}
					return "", nil, "npm"
				}
				if _, ok := scripts["test"]; ok {
					return "npm", []string{"test", "--silent"}, "npm"
				}
			}
		}
	}
	if _, err := os.Stat(filepath.Join(root, "Cargo.toml")); err == nil && evalAllowlisted("cargo") {
		if collectOnly {
			return "", nil, "cargo"
		}
		return "cargo", []string{"test"}, "cargo"
	}
	if wrap, ok := evalWrapper(root, "mvnw", "mvnw.cmd"); ok {
		if collectOnly {
			return "", nil, "mvn"
		}
		return wrap, []string{"test"}, "mvn"
	}
	if wrap, ok := evalWrapper(root, "gradlew", "gradlew.cmd"); ok {
		if collectOnly {
			return "", nil, "gradle"
		}
		return wrap, []string{"test"}, "gradle"
	}
	return "", nil, ""
}

func evalWrapper(root, unix, win string) (string, bool) {
	candidates := []string{}
	if runtime.GOOS == "windows" {
		candidates = []string{win, unix}
	} else {
		candidates = []string{unix, win}
	}
	for _, name := range candidates {
		p := filepath.Join(root, name)
		if fileExists(p) {
			return p, true
		}
	}
	return "", false
}

func evalParseCollected(root, stdout, hint string) []string {
	if hint == "go" {
		return []string{}
	}
	seen := map[string]struct{}{}
	out := []string{}
	for _, line := range strings.Split(stdout, "\n") {
		line = strings.TrimSpace(line)
		if line == "" {
			continue
		}
		if i := strings.Index(line, "::"); i >= 0 {
			line = line[:i]
		}
		rel := filepath.ToSlash(line)
		if !strings.Contains(rel, "/") && !strings.Contains(rel, ".") {
			continue
		}
		if filepath.IsAbs(rel) {
			if r, err := filepath.Rel(root, rel); err == nil {
				rel = filepath.ToSlash(r)
			}
		}
		if _, err := scanner.IsAllowedPath(root, rel); err == nil {
			if _, ok := seen[rel]; !ok {
				seen[rel] = struct{}{}
				out = append(out, rel)
			}
		}
	}
	return out
}

func evalParseGoNames(stdout string) []string {
	out := []string{}
	seen := map[string]struct{}{}
	for _, line := range strings.Split(stdout, "\n") {
		name := strings.TrimSpace(line)
		if name == "" {
			continue
		}
		fields := strings.Fields(name)
		if len(fields) == 0 {
			continue
		}
		if fields[0] == "ok" || fields[0] == "?" || fields[0] == "FAIL" {
			continue
		}
		n := fields[0]
		if strings.HasPrefix(n, "Test") || strings.HasPrefix(n, "Fuzz") || strings.HasPrefix(n, "Benchmark") {
			if _, ok := seen[n]; ok {
				continue
			}
			seen[n] = struct{}{}
			out = append(out, n)
		}
	}
	return out
}

func evalPytestNoTests(text string) bool {
	return strings.Contains(text, "no tests ran") || strings.Contains(text, "collected 0 items")
}

func evalGoNoTests(stdout string) bool {
	sawOk := false
	sawFail := false
	for _, line := range strings.Split(stdout, "\n") {
		fields := strings.Fields(strings.TrimSpace(line))
		if len(fields) == 0 {
			continue
		}
		switch fields[0] {
		case "ok", "PASS":
			sawOk = true
		case "FAIL":
			sawFail = true
		}
	}
	return !sawOk && !sawFail
}

var evalHunkHeader = regexp.MustCompile(`^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@`)

func evalParseDiffHunks(root, diff string) []map[string]any {
	out := []map[string]any{}
	current := ""
	for _, line := range strings.Split(diff, "\n") {
		if strings.HasPrefix(line, "+++ b/") {
			rel := filepath.ToSlash(strings.TrimPrefix(line, "+++ b/"))
			if rel == "/dev/null" || rel == "dev/null" {
				current = ""
				continue
			}
			if _, err := scanner.IsAllowedPath(root, rel); err != nil {
				current = ""
				continue
			}
			current = rel
			continue
		}
		if current == "" {
			continue
		}
		m := evalHunkHeader.FindStringSubmatch(line)
		if m == nil {
			continue
		}
		start, err := strconv.Atoi(m[1])
		if err != nil || start < 1 {
			continue
		}
		count := 1
		if m[2] != "" {
			if n, err := strconv.Atoi(m[2]); err == nil {
				count = n
			}
		}
		if count <= 0 {
			continue
		}
		out = append(out, map[string]any{
			"path":  current,
			"start": start,
			"end":   start + count - 1,
		})
	}
	return out
}

func (r *Runtime) handleRunTypecheck(raw json.RawMessage) (any, error) {
	var params struct {
		ProjectID  string `json:"project_id"`
		TimeoutSec int    `json:"timeout_sec"`
	}
	if err := json.Unmarshal(raw, &params); err != nil {
		return nil, err
	}
	root, err := r.resolveProjectRoot(params.ProjectID)
	if err != nil {
		return nil, err
	}
	bin, argv, skipped := evalTypecheckCmd(root)
	if skipped {
		return evalRunResult{OK: true, Skipped: true, Kind: "skipped"}.Map(), nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), evalTimeoutSec(params.TimeoutSec, 120))
	defer cancel()
	res := evalRunCmd(ctx, root, bin, argv, false)
	return res.Map(), nil
}

func evalTypecheckCmd(root string) (bin string, argv []string, skipped bool) {
	if fileExists(filepath.Join(root, "tsconfig.json")) && evalAllowlisted("tsc") {
		if _, err := exec.LookPath("tsc"); err != nil {
			return "", nil, true
		}
		return "tsc", []string{"--noEmit"}, false
	}
	if fileExists(filepath.Join(root, "go.mod")) && evalAllowlisted("go") {
		if _, err := exec.LookPath("go"); err != nil {
			return "", nil, true
		}
		return "go", []string{"vet", "./..."}, false
	}
	if fileExists(filepath.Join(root, "Cargo.toml")) && evalAllowlisted("cargo") {
		if _, err := exec.LookPath("cargo"); err != nil {
			return "", nil, true
		}
		return "cargo", []string{"check"}, false
	}
	if !evalHasPython(root) {
		return "", nil, true
	}
	if evalPyprojectHasMypy(root) && evalAllowlisted("mypy") {
		if _, err := exec.LookPath("mypy"); err == nil {
			return "mypy", []string{"."}, false
		}
	}
	if evalAllowlisted("python") {
		if _, err := exec.LookPath("python"); err != nil {
			return "", nil, true
		}
		return "python", []string{"-m", "compileall", "-q", "."}, false
	}
	return "", nil, true
}

func evalHasPython(root string) bool {
	for _, name := range []string{"pyproject.toml", "setup.py", "setup.cfg"} {
		if fileExists(filepath.Join(root, name)) {
			return true
		}
	}
	found := false
	_ = filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		if d.IsDir() {
			switch d.Name() {
			case "node_modules", "vendor", ".git", "__pycache__", "dist", "build":
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(strings.ToLower(d.Name()), ".py") {
			return nil
		}
		rel, relErr := filepath.Rel(root, path)
		if relErr != nil {
			return nil
		}
		if _, err := scanner.IsAllowedPath(root, filepath.ToSlash(rel)); err != nil {
			return nil
		}
		found = true
		return io.EOF
	})
	return found
}

func evalPyprojectHasMypy(root string) bool {
	b, err := os.ReadFile(filepath.Join(root, "pyproject.toml"))
	if err != nil {
		return false
	}
	return bytes.Contains(b, []byte("[tool.mypy]")) || bytes.Contains(b, []byte("[tool.mypy."))
}

func fileExists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

func (r *Runtime) handleMutateChanged(raw json.RawMessage) (any, error) {
	var params struct {
		ProjectID  string `json:"project_id"`
		TimeoutSec int    `json:"timeout_sec"`
		Mutants    []struct {
			ID          string `json:"id"`
			Path        string `json:"path"`
			StartByte   int    `json:"start_byte"`
			EndByte     int    `json:"end_byte"`
			Replacement string `json:"replacement"`
		} `json:"mutants"`
	}
	if err := json.Unmarshal(raw, &params); err != nil {
		return nil, err
	}
	root, err := r.resolveProjectRoot(params.ProjectID)
	if err != nil {
		return nil, err
	}
	survivors := []map[string]any{}
	cmd, argv, _ := evalTestCommand(root, false, false)
	if cmd == "" {
		return map[string]any{"survivors": survivors, "tests_ran": false, "coverage_unknown": true, "timed_out": false}, nil
	}
	outer := evalTimeoutSec(params.TimeoutSec, 180)
	deadline := time.Now().Add(outer)
	executed := 0
	timedOut := false
	coverageUnknown := true
	if fileExists(filepath.Join(root, "coverage.json")) || fileExists(filepath.Join(root, "coverage.xml")) {
		coverageUnknown = false
	}
	for _, m := range params.Mutants {
		if time.Now().After(deadline) {
			timedOut = true
			break
		}
		if _, err := scanner.IsAllowedPath(root, m.Path); err != nil {
			continue
		}
		abs := filepath.Join(root, filepath.FromSlash(m.Path))
		orig, err := os.ReadFile(abs)
		if err != nil {
			continue
		}
		if m.StartByte < 0 || m.EndByte > len(orig) || m.StartByte > m.EndByte {
			continue
		}
		line := 1 + bytes.Count(orig[:m.StartByte], []byte("\n"))
		if covered, known := evalLineCovered(root, m.Path, line); known && !covered {
			continue
		}
		remain := time.Until(deadline)
		if remain < time.Second {
			timedOut = true
			break
		}
		per := 60 * time.Second
		if remain < per {
			per = remain
		}
		patched := append([]byte{}, orig[:m.StartByte]...)
		patched = append(patched, []byte(m.Replacement)...)
		patched = append(patched, orig[m.EndByte:]...)
		if err := os.WriteFile(abs, patched, 0644); err != nil {
			continue
		}
		func() {
			defer func() { _ = os.WriteFile(abs, orig, 0644) }()
			ctx, cancel := context.WithTimeout(context.Background(), per)
			defer cancel()
			c := exec.CommandContext(ctx, cmd, argv...)
			c.Dir = root
			err = c.Run()
			executed++
			if ctx.Err() == context.DeadlineExceeded {
				timedOut = true
				return
			}
			if err == nil {
				survivors = append(survivors, map[string]any{
					"id":         m.ID,
					"path":       m.Path,
					"start_byte": m.StartByte,
					"start_line": line,
				})
			}
		}()
	}
	return map[string]any{
		"survivors":        survivors,
		"tests_ran":        executed > 0,
		"timed_out":        timedOut,
		"coverage_unknown": coverageUnknown,
		"mutants_run":      executed,
	}, nil
}

func evalLineCovered(root, rel string, line int) (covered bool, known bool) {
	if b, err := os.ReadFile(filepath.Join(root, "coverage.json")); err == nil {
		return evalCoverageJSON(b, rel, line)
	}
	if b, err := os.ReadFile(filepath.Join(root, "coverage.xml")); err == nil {
		return evalCoverageXML(b, rel, line)
	}
	return true, false
}

func evalCoverageJSON(raw []byte, rel string, line int) (bool, bool) {
	var doc map[string]any
	if json.Unmarshal(raw, &doc) != nil {
		return true, false
	}
	files, _ := doc["files"].(map[string]any)
	if files == nil {
		return true, false
	}
	want := filepath.ToSlash(rel)
	var row map[string]any
	for k, v := range files {
		if filepath.ToSlash(k) == want || strings.HasSuffix(filepath.ToSlash(k), "/"+want) {
			row, _ = v.(map[string]any)
			break
		}
	}
	if row == nil {
		return false, true
	}
	if execLines, ok := row["executed_lines"].([]any); ok {
		for _, item := range execLines {
			n, _ := item.(float64)
			if int(n) == line {
				return true, true
			}
		}
		return false, true
	}
	return true, false
}

func evalCoverageXML(raw []byte, rel string, line int) (bool, bool) {
	type xmlLine struct {
		Number int `xml:"number,attr"`
		Hits   int `xml:"hits,attr"`
	}
	type xmlClass struct {
		Filename string    `xml:"filename,attr"`
		Lines    []xmlLine `xml:"lines>line"`
	}
	type xmlRoot struct {
		Classes []xmlClass `xml:"packages>package>classes>class"`
	}
	var doc xmlRoot
	if xml.Unmarshal(raw, &doc) != nil {
		return true, false
	}
	want := filepath.ToSlash(rel)
	foundFile := false
	for _, cls := range doc.Classes {
		name := filepath.ToSlash(cls.Filename)
		if name != want && !strings.HasSuffix(name, "/"+want) {
			continue
		}
		foundFile = true
		for _, ln := range cls.Lines {
			if ln.Number == line {
				return ln.Hits > 0, true
			}
		}
	}
	if foundFile {
		return false, true
	}
	return true, false
}

func evalHttpGet(target string, timeout time.Duration) map[string]any {
	parsed, err := url.Parse(strings.TrimSpace(target))
	start := time.Now()
	base := map[string]any{"url": target, "connected": false, "refused": false, "timeout": false, "status": 0, "ms": 0}
	if err != nil || parsed.Scheme == "" || parsed.Host == "" {
		base["error"] = "invalid url"
		return base
	}
	if !isLoopbackHost(parsed.Hostname()) {
		base["error"] = "http_probe host is not loopback"
		return base
	}
	client := &http.Client{
		Timeout: timeout,
		CheckRedirect: func(req *http.Request, via []*http.Request) error {
			if req == nil || req.URL == nil || !isLoopbackHost(req.URL.Hostname()) {
				return http.ErrUseLastResponse
			}
			if len(via) >= 5 {
				return http.ErrUseLastResponse
			}
			return nil
		},
	}
	resp, err := client.Get(parsed.String())
	base["ms"] = time.Since(start).Milliseconds()
	if err != nil {
		low := strings.ToLower(err.Error())
		base["refused"] = strings.Contains(low, "refused") || strings.Contains(err.Error(), "No connection")
		base["timeout"] = strings.Contains(low, "timeout")
		base["error"] = err.Error()
		return base
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 16*1024))
	base["connected"] = true
	base["status"] = resp.StatusCode
	base["body"] = evalTruncate(string(body))
	return base
}

func (r *Runtime) handleHttpProbe(raw json.RawMessage) (any, error) {
	var params struct {
		ProjectID  string `json:"project_id"`
		URL        string `json:"url"`
		TimeoutSec int    `json:"timeout_sec"`
	}
	if err := json.Unmarshal(raw, &params); err != nil {
		return nil, err
	}
	if _, err := r.resolveProjectRoot(params.ProjectID); err != nil {
		return nil, err
	}
	out := evalHttpGet(params.URL, evalTimeoutSec(params.TimeoutSec, 5))
	if err, _ := out["error"].(string); err == "http_probe host is not loopback" || err == "invalid url" {
		return nil, fmt.Errorf("%s", err)
	}
	return out, nil
}

func (r *Runtime) handleHttpProbeParallel(raw json.RawMessage) (any, error) {
	var params struct {
		ProjectID   string   `json:"project_id"`
		URLs        []string `json:"urls"`
		Concurrency int      `json:"concurrency"`
		TimeoutSec  int      `json:"timeout_sec"`
	}
	if err := json.Unmarshal(raw, &params); err != nil {
		return nil, err
	}
	if _, err := r.resolveProjectRoot(params.ProjectID); err != nil {
		return nil, err
	}
	n := params.Concurrency
	if n < 1 {
		n = 8
	}
	if n > 32 {
		n = 32
	}
	timeout := evalTimeoutSec(params.TimeoutSec, 5)
	urls := params.URLs
	if len(urls) > 32 {
		urls = urls[:32]
	}
	results := make([]map[string]any, len(urls))
	var wg sync.WaitGroup
	sem := make(chan struct{}, n)
	for i, u := range urls {
		wg.Add(1)
		go func(i int, u string) {
			defer wg.Done()
			sem <- struct{}{}
			defer func() { <-sem }()
			hit := evalHttpGet(u, timeout)
			if err, _ := hit["error"].(string); err == "http_probe host is not loopback" || err == "invalid url" {
				hit["connected"] = false
			}
			results[i] = hit
		}(i, u)
	}
	wg.Wait()
	return map[string]any{"results": results}, nil
}

func (r *Runtime) handleCliProbe(raw json.RawMessage) (any, error) {
	var params struct {
		ProjectID  string   `json:"project_id"`
		Argv       []string `json:"argv"`
		TimeoutSec int      `json:"timeout_sec"`
	}
	if err := json.Unmarshal(raw, &params); err != nil {
		return nil, err
	}
	root, err := r.resolveProjectRoot(params.ProjectID)
	if err != nil {
		return nil, err
	}
	if len(params.Argv) == 0 {
		return nil, fmt.Errorf("argv required")
	}
	bin := params.Argv[0]
	if strings.Contains(bin, "/") || strings.Contains(bin, `\`) {
		rel := filepath.ToSlash(bin)
		abs, err := scanner.IsAllowedPath(root, rel)
		if err != nil {
			return nil, err
		}
		bin = abs
	} else if !evalAllowlisted(bin) {
		return map[string]any{
			"started": false, "exit_code": -1, "error": "bin not allowlisted",
			"ok": false, "timed_out": false, "skipped": true, "kind": "skipped",
		}, nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), evalTimeoutSec(params.TimeoutSec, 30))
	defer cancel()
	c := exec.CommandContext(ctx, bin, params.Argv[1:]...)
	c.Dir = root
	err = c.Run()
	code := 0
	started := true
	kind := "ok"
	timedOut := false
	ok := err == nil
	if err != nil {
		if ctx.Err() == context.DeadlineExceeded {
			kind = "timeout"
			timedOut = true
			ok = false
			code = -1
		} else if ee, okk := err.(*exec.ExitError); okk {
			code = ee.ExitCode()
			kind = "fail"
			ok = false
		} else if _, okk := err.(*exec.Error); okk {
			started = false
			code = -1
			kind = "skipped"
			ok = false
		} else {
			code = 1
			kind = "fail"
			ok = false
		}
	}
	return map[string]any{
		"started": started, "exit_code": code, "ok": ok,
		"timed_out": timedOut, "skipped": kind == "skipped", "kind": kind,
	}, nil
}

func (r *Runtime) handleRunFuzz(raw json.RawMessage) (any, error) {
	var params struct {
		ProjectID    string   `json:"project_id"`
		TimeoutSec   int      `json:"timeout_sec"`
		Seed         int      `json:"seed"`
		ReproduceN   int      `json:"reproduce_n"`
		ChangedPaths []string `json:"changed_paths"`
		Corpus       []string `json:"corpus"`
	}
	if err := json.Unmarshal(raw, &params); err != nil {
		return nil, err
	}
	root, err := r.resolveProjectRoot(params.ProjectID)
	if err != nil {
		return nil, err
	}
	sec := params.TimeoutSec
	if sec <= 0 {
		sec = 20
	}
	if sec > 60 {
		sec = 60
	}
	seed := params.Seed
	if seed == 0 {
		seed = 1337
	}
	repro := params.ReproduceN
	if repro <= 0 {
		repro = 3
	}
	if fileExists(filepath.Join(root, "go.mod")) && evalAllowlisted("go") {
		return evalRunGoFuzz(root, sec, seed, repro, params.ChangedPaths, params.Corpus)
	}
	if py := evalPythonFuzzFiles(root); len(py) > 0 {
		return evalRunPythonFuzz(root, py[0], sec)
	}
	if evalHasCargoFuzz(root) && evalAllowlisted("cargo") {
		return evalRunCargoFuzz(root, sec)
	}
	if script := evalPackageScript(root, "fuzz"); script != "" && evalAllowlisted("npm") {
		ctx, cancel := context.WithTimeout(context.Background(), time.Duration(sec)*time.Second)
		defer cancel()
		res := evalRunCmd(ctx, root, "npm", []string{"run", "fuzz", "--silent"}, false)
		out := res.Map()
		out["family"] = "npm"
		return out, nil
	}
	return evalRunResult{OK: true, Skipped: true, Kind: "skipped"}.Map(), nil
}

func evalPackageScript(root, key string) string {
	data, err := os.ReadFile(filepath.Join(root, "package.json"))
	if err != nil {
		return ""
	}
	var doc map[string]any
	if json.Unmarshal(data, &doc) != nil {
		return ""
	}
	scripts, _ := doc["scripts"].(map[string]any)
	if scripts == nil {
		return ""
	}
	val, ok := scripts[key]
	if !ok {
		return ""
	}
	s, _ := val.(string)
	return s
}

func evalPythonFuzzFiles(root string) []string {
	out := []string{}
	_ = filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			if d != nil && d.IsDir() {
				switch d.Name() {
				case "node_modules", "vendor", ".git":
					return filepath.SkipDir
				}
			}
			return nil
		}
		name := d.Name()
		if !strings.HasPrefix(name, "fuzz_") || !strings.HasSuffix(name, ".py") {
			return nil
		}
		rel, relErr := filepath.Rel(root, path)
		if relErr != nil {
			return nil
		}
		rel = filepath.ToSlash(rel)
		if _, err := scanner.IsAllowedPath(root, rel); err != nil {
			return nil
		}
		b, err := os.ReadFile(path)
		if err != nil || !bytes.Contains(b, []byte("atheris")) {
			return nil
		}
		out = append(out, rel)
		if len(out) >= 2 {
			return io.EOF
		}
		return nil
	})
	return out
}

func evalHasCargoFuzz(root string) bool {
	info, err := os.Stat(filepath.Join(root, "fuzz"))
	return err == nil && info.IsDir() && fileExists(filepath.Join(root, "Cargo.toml"))
}

func evalRunPythonFuzz(root, rel string, sec int) (map[string]any, error) {
	bin := "python"
	if _, err := exec.LookPath(bin); err != nil {
		bin = "python3"
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Duration(sec)*time.Second)
	defer cancel()
	res := evalRunCmd(ctx, root, bin, []string{filepath.FromSlash(rel)}, false)
	out := res.Map()
	out["family"] = "atheris"
	out["target"] = rel
	return out, nil
}

func evalRunCargoFuzz(root string, sec int) (map[string]any, error) {
	ctx, cancel := context.WithTimeout(context.Background(), time.Duration(sec)*time.Second)
	defer cancel()
	res := evalRunCmd(ctx, root, "cargo", []string{"fuzz", "run", "--", "-max_total_time=" + strconv.Itoa(sec)}, false)
	out := res.Map()
	out["family"] = "cargo-fuzz"
	if res.Kind == "timeout" {
		out["ok"] = true
		out["kind"] = "timeout"
		out["timed_out"] = true
	}
	return out, nil
}

func evalRunGoFuzz(root string, sec, seed, repro int, changed, corpus []string) (map[string]any, error) {
	pkgs := evalGoFuzzPackages(root, changed, 2)
	per := sec
	if len(pkgs) > 1 {
		per = sec / len(pkgs)
		if per < 5 {
			per = 5
		}
	}
	var last map[string]any
	for _, pkg := range pkgs {
		out, err := evalRunGoFuzzOne(root, pkg, per, seed, repro, corpus)
		if err != nil {
			return nil, err
		}
		last = out
		kind, _ := out["kind"].(string)
		if kind == "fail" {
			return out, nil
		}
	}
	if last == nil {
		return evalRunResult{OK: true, Skipped: true, Kind: "skipped", Hint: "go"}.Map(), nil
	}
	return last, nil
}

func evalRunGoFuzzOne(root, pkg string, sec, seed, repro int, corpus []string) (map[string]any, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	res := evalRunCmd(ctx, root, "go", []string{"test", pkg, "-list", "^Fuzz"}, false)
	cancel()
	names := evalParseGoNames(res.Stdout)
	fuzzNames := []string{}
	for _, n := range names {
		if strings.HasPrefix(n, "Fuzz") {
			fuzzNames = append(fuzzNames, n)
		}
	}
	if len(fuzzNames) == 0 {
		return evalRunResult{OK: true, Skipped: true, Kind: "skipped", Hint: "go"}.Map(), nil
	}
	target := fuzzNames[0]
	fuzzTime := strconv.Itoa(sec) + "s"
	argv := []string{"test", pkg, "-fuzz=" + target, "-fuzztime=" + fuzzTime, "-run=^$"}
	if seed != 0 {
		argv = append(argv, "-fuzzminimizetime=0s")
		_ = seed
	}
	for _, item := range corpus {
		if item == "" {
			continue
		}
		_ = evalWriteGoCorpus(root, pkg, target, []byte(item))
	}
	runCtx, runCancel := context.WithTimeout(context.Background(), time.Duration(sec+5)*time.Second)
	defer runCancel()
	run := evalRunCmd(runCtx, root, "go", argv, false)
	out := run.Map()
	out["family"] = "go"
	out["target"] = target
	out["package"] = pkg
	if run.Kind == "timeout" {
		out["ok"] = true
		out["kind"] = "timeout"
		out["timed_out"] = true
		_ = evalCleanGoCorpusTemp(root, pkg, target)
		return out, nil
	}
	crash := evalReadFailingInput(run.Stdout + "\n" + run.Stderr)
	if crash != nil && run.Kind == "fail" {
		okRepro := true
		for i := 0; i < repro; i++ {
			_ = evalWriteGoCorpus(root, pkg, target, crash)
			cctx, ccancel := context.WithTimeout(context.Background(), 30*time.Second)
			again := evalRunCmd(cctx, root, "go", []string{"test", pkg, "-run=" + target}, false)
			ccancel()
			if again.OK {
				okRepro = false
				break
			}
		}
		out["reproduced"] = okRepro
		out["crash_input"] = string(crash)
		sum := sha256.Sum256(crash)
		out["crash_sha256"] = hex.EncodeToString(sum[:])
		if !okRepro {
			out["kind"] = "ok"
			out["ok"] = true
		}
	}
	_ = evalCleanGoCorpusTemp(root, pkg, target)
	return out, nil
}

func evalGoFuzzPackages(root string, changed []string, capN int) []string {
	if capN < 1 {
		capN = 1
	}
	seen := map[string]bool{}
	out := []string{}
	for _, p := range changed {
		pkg := evalGoFuzzPackage(root, []string{p})
		if pkg == "" || seen[pkg] {
			continue
		}
		seen[pkg] = true
		out = append(out, pkg)
		if len(out) >= capN {
			return out
		}
	}
	if len(out) == 0 {
		return []string{"./..."}
	}
	return out
}

func evalGoFuzzPackage(root string, changed []string) string {
	for _, p := range changed {
		rel := filepath.ToSlash(p)
		dir := filepath.ToSlash(filepath.Dir(rel))
		if dir == "." || dir == "" {
			return "./..."
		}
		if _, err := scanner.IsAllowedPath(root, dir+"/x.go"); err != nil && !fileExists(filepath.Join(root, filepath.FromSlash(dir))) {
			continue
		}
		if fileExists(filepath.Join(root, filepath.FromSlash(dir))) {
			return "./" + dir
		}
	}
	return "./..."
}

func evalGoCorpusBase(root, pkg string) string {
	dir := strings.TrimPrefix(pkg, "./")
	if dir == "..." || dir == "" {
		return root
	}
	return filepath.Join(root, filepath.FromSlash(dir))
}

func evalWriteGoCorpus(root, pkg, target string, blob []byte) error {
	if len(blob) > evalStdioCap {
		blob = blob[:evalStdioCap]
	}
	folder := filepath.Join(evalGoCorpusBase(root, pkg), "testdata", "fuzz", target)
	if err := os.MkdirAll(folder, 0755); err != nil {
		return err
	}
	sum := sha256.Sum256(blob)
	name := "eval-" + hex.EncodeToString(sum[:8])
	return os.WriteFile(filepath.Join(folder, name), blob, 0644)
}

func evalCleanGoCorpusTemp(root, pkg, target string) error {
	folder := filepath.Join(evalGoCorpusBase(root, pkg), "testdata", "fuzz", target)
	entries, err := os.ReadDir(folder)
	if err != nil {
		return nil
	}
	for _, e := range entries {
		if strings.HasPrefix(e.Name(), "eval-") {
			_ = os.Remove(filepath.Join(folder, e.Name()))
		}
	}
	return nil
}

func evalReadFailingInput(text string) []byte {
	const prefix = "Failing input written to "
	for _, line := range strings.Split(text, "\n") {
		trim := strings.TrimSpace(line)
		if !strings.HasPrefix(trim, prefix) {
			continue
		}
		path := strings.TrimSpace(strings.TrimPrefix(trim, prefix))
		path = strings.Trim(path, "`\"")
		if path == "" {
			continue
		}
		b, err := os.ReadFile(path)
		if err != nil {
			continue
		}
		if len(b) > evalStdioCap {
			b = b[:evalStdioCap]
		}
		return b
	}
	return nil
}
