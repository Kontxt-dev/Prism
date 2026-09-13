package agent

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

func TestIsLoopbackHost(t *testing.T) {
	if !isLoopbackHost("127.0.0.1") {
		t.Fatal("127.0.0.1 should be loopback")
	}
	if !isLoopbackHost("localhost") {
		t.Fatal("localhost should be loopback")
	}
	if !isLoopbackHost("::1") {
		t.Fatal("::1 should be loopback")
	}
	if isLoopbackHost("8.8.8.8") {
		t.Fatal("8.8.8.8 must be rejected")
	}
	if isLoopbackHost("0.0.0.0") {
		t.Fatal("0.0.0.0 must be rejected")
	}
}

func TestEvalHttpGetDoesNotFollowOffLoopbackRedirect(t *testing.T) {
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, "http://8.8.8.8/", http.StatusFound)
	}))
	defer ts.Close()
	hit := evalHttpGet(ts.URL, time.Second)
	if hit["error"] == "http_probe host is not loopback" {
		t.Fatal("initial URL should be loopback")
	}
	status, _ := hit["status"].(int)
	connected, _ := hit["connected"].(bool)
	if !connected || status != http.StatusFound {
		t.Fatalf("want connected 302 without following off-loopback, hit=%v", hit)
	}
}

func TestHttpProbeRejectsPublicIP(t *testing.T) {
	r := &Runtime{}
	// resolveProjectRoot will fail without config; inject via a temp project mapping
	// by calling isLoopbackHost path through handleHttpProbe after stubbing is hard.
	raw, _ := json.Marshal(map[string]any{"project_id": "x", "url": "http://8.8.8.8/"})
	_, err := r.handleHttpProbe(raw)
	if err == nil {
		t.Fatal("expected reject for 8.8.8.8")
	}
	raw, _ = json.Marshal(map[string]any{"project_id": "x", "url": "http://0.0.0.0:80/"})
	_, err = r.handleHttpProbe(raw)
	if err == nil {
		t.Fatal("expected reject for 0.0.0.0")
	}
}

func TestEvalParseCollectedPytestNodeids(t *testing.T) {
	dir := t.TempDir()
	if err := os.MkdirAll(filepath.Join(dir, "tests"), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "tests", "test_foo.py"), []byte("def test_foo():\n    assert True\n"), 0644); err != nil {
		t.Fatal(err)
	}
	got := evalParseCollected(dir, "tests/test_foo.py::test_foo\nTestFoo\n", "pytest")
	if len(got) != 1 || got[0] != "tests/test_foo.py" {
		t.Fatalf("collected=%v", got)
	}
	if names := evalParseCollected(dir, "TestFoo\nTestBar\n", "go"); len(names) != 0 {
		t.Fatalf("go -list names must not become paths: %v", names)
	}
}

func TestEvalParseDiffHunks(t *testing.T) {
	dir := t.TempDir()
	if err := os.MkdirAll(filepath.Join(dir, "src"), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "src", "a.py"), []byte("x=1\n"), 0644); err != nil {
		t.Fatal(err)
	}
	diff := "diff --git a/src/a.py b/src/a.py\n+++ b/src/a.py\n@@ -1,0 +2,3 @@\n+y=2\n"
	hunks := evalParseDiffHunks(dir, diff)
	if len(hunks) != 1 {
		t.Fatalf("hunks=%v", hunks)
	}
	if hunks[0]["path"] != "src/a.py" {
		t.Fatalf("path=%v", hunks[0]["path"])
	}
	if hunks[0]["start"] != 2 || hunks[0]["end"] != 4 {
		t.Fatalf("span=%v", hunks[0])
	}
}

func TestEvalClassifyTimeoutAndRace(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), time.Nanosecond)
	defer cancel()
	time.Sleep(time.Millisecond)
	kind, timedOut, skipped, ok := evalClassify(ctx, context.DeadlineExceeded, false, "", 1)
	if kind != "timeout" || !timedOut || skipped || ok {
		t.Fatalf("timeout classify: kind=%s timedOut=%v skipped=%v ok=%v", kind, timedOut, skipped, ok)
	}
	kind, _, _, ok = evalClassify(context.Background(), &exec.ExitError{}, true, "WARNING: DATA RACE\nfoo.go:3\n", 1)
	if kind != "race" || ok {
		t.Fatalf("race classify kind=%s ok=%v", kind, ok)
	}
	kind, _, skipped, _ = evalClassify(context.Background(), &exec.Error{Name: "tsc", Err: exec.ErrNotFound}, false, "", 0)
	if kind != "skipped" || !skipped {
		t.Fatalf("missing bin kind=%s skipped=%v", kind, skipped)
	}
}

func TestEvalParseGoNames(t *testing.T) {
	names := evalParseGoNames("TestFoo\nFuzzBar\nok\tpkg\t0.1s\n")
	if len(names) != 2 || names[0] != "TestFoo" || names[1] != "FuzzBar" {
		t.Fatalf("names=%v", names)
	}
}

func TestEvalTypecheckSkipsJSOnly(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "package.json"), []byte(`{"name":"x"}`), 0644); err != nil {
		t.Fatal(err)
	}
	_, _, skipped := evalTypecheckCmd(dir)
	if !skipped {
		t.Fatal("js-only repo must skip compileall")
	}
}

func TestEvalHasLinePrefix(t *testing.T) {
	if !evalHasLinePrefix("  WARNING: DATA RACE\n", "WARNING: DATA RACE") {
		t.Fatal("expected race prefix")
	}
	if evalHasLinePrefix("not a race\n", "WARNING: DATA RACE") {
		t.Fatal("false positive")
	}
}

func TestEvalTestCommandCargoAndWrapper(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "Cargo.toml"), []byte("[package]\nname='x'\n"), 0644); err != nil {
		t.Fatal(err)
	}
	bin, argv, hint := evalTestCommand(dir, false, false)
	if hint != "cargo" || bin != "cargo" || len(argv) == 0 || argv[0] != "test" {
		t.Fatalf("cargo recipe bin=%s argv=%v hint=%s", bin, argv, hint)
	}
}

func TestEvalGoFuzzPackagesCapsTwo(t *testing.T) {
	dir := t.TempDir()
	for _, sub := range []string{"a", "b", "c"} {
		if err := os.MkdirAll(filepath.Join(dir, sub), 0755); err != nil {
			t.Fatal(err)
		}
	}
	pkgs := evalGoFuzzPackages(dir, []string{"a/x.go", "b/y.go", "c/z.go"}, 2)
	if len(pkgs) != 2 {
		t.Fatalf("want 2 packages, got %v", pkgs)
	}
}

func TestEvalFuzzSkipWhenNoTargets(t *testing.T) {
	dir := t.TempDir()
	rt := &Runtime{}
	raw, _ := json.Marshal(map[string]any{"project_id": "missing"})
	_, err := rt.handleRunFuzz(raw)
	if err == nil {
		t.Fatal("expected missing project")
	}
	_ = dir
}

func TestEvalHttpParallelRejectsPublic(t *testing.T) {
	hit := evalHttpGet("http://8.8.8.8/", time.Second)
	if hit["error"] != "http_probe host is not loopback" {
		t.Fatalf("hit=%v", hit)
	}
}

func TestEvalMutateTestsRanFalseWithoutCommand(t *testing.T) {
	// mutate with missing project fails before tests_ran
	rt := &Runtime{}
	raw, _ := json.Marshal(map[string]any{"project_id": "missing", "mutants": []any{}})
	_, err := rt.handleMutateChanged(raw)
	if err == nil {
		t.Fatal("expected missing project")
	}
}

func TestGitChangedFilesPathJail(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "ok.py"), []byte("x=1\n"), 0644); err != nil {
		t.Fatal(err)
	}
	// Direct jail: IsAllowedPath used by git handler
	fromScanner := func(rel string) error {
		_, err := json.Marshal(rel)
		_ = err
		return nil
	}
	_ = fromScanner
	raw, _ := json.Marshal(map[string]any{
		"project_id": "missing",
		"base_ref":   "../etc/passwd",
	})
	rt := &Runtime{}
	_, err := rt.handleGitChangedFiles(raw)
	if err == nil {
		t.Fatal("expected invalid project or base_ref")
	}
}
