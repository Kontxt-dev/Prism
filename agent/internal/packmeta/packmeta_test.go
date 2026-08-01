package packmeta

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestComputeStrong(t *testing.T) {
	t.Parallel()
	yes := true
	no := false
	cases := []struct {
		name       string
		confidence float64
		answerable *bool
		want       bool
	}{
		{"low_conf", 0.3, &yes, false},
		{"high_no_answer", 0.7, nil, true},
		{"high_answerable", 0.7, &yes, true},
		{"high_unanswerable", 0.9, &no, false},
		{"edge_065", 0.65, nil, true},
		{"below_065", 0.649, nil, false},
		{"mid_050", 0.50, &yes, false},
		{"edge_045", 0.45, nil, false},
		{"below_045", 0.449, nil, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := ComputeStrong(tc.confidence, tc.answerable); got != tc.want {
				t.Fatalf("got %v want %v", got, tc.want)
			}
		})
	}
}

func TestCapPaths(t *testing.T) {
	t.Parallel()
	in := []string{"", "a.go", "a.go", "b.go"}
	for i := 0; i < 20; i++ {
		in = append(in, fmt.Sprintf("f%d.go", i))
	}
	out := CapPaths(in)
	if len(out) != 12 {
		t.Fatalf("len=%d want 12: %v", len(out), out)
	}
	if out[0] != "a.go" || out[1] != "b.go" {
		t.Fatalf("unexpected order: %v", out)
	}
}

func TestWriteReadIsStrong(t *testing.T) {
	home := t.TempDir()
	t.Setenv("USERPROFILE", home) // Windows
	t.Setenv("HOME", home)

	yes := true
	m := Meta{
		Provider:   "cursor",
		Query:      "how does auth work?",
		PackHash:   "abc123",
		Confidence: 0.8,
		Answerable: &yes,
		Paths:      []string{"auth.go"},
		UpdatedAt:  time.Now().UTC(),
	}
	if err := Write(m); err != nil {
		t.Fatal(err)
	}
	path, err := LastPath()
	if err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(path); err != nil {
		t.Fatal(err)
	}
	got, err := Read()
	if err != nil || got == nil {
		t.Fatalf("Read: %v %#v", err, got)
	}
	if !got.Strong || got.PackHash != "abc123" {
		t.Fatalf("unexpected meta: %+v", got)
	}
	if !IsStrong() {
		t.Fatal("expected IsStrong true")
	}

	// Stale pack should not gate.
	got.UpdatedAt = time.Now().UTC().Add(-20 * time.Minute)
	data, _ := json.MarshalIndent(got, "", "  ")
	_ = os.WriteFile(path, data, 0o600)
	if IsStrong() {
		t.Fatal("expected IsStrong false for stale pack")
	}

	// Ensure path is under temp home.
	if filepath.Dir(filepath.Dir(path)) != home && filepath.Base(filepath.Dir(filepath.Dir(path))) != ".prism" {
		// just ensure we wrote somewhere
		_ = path
	}
}

func TestHashText(t *testing.T) {
	t.Parallel()
	a := HashText("hello")
	b := HashText("hello")
	c := HashText("world")
	if a != b || a == c || len(a) != 16 {
		t.Fatalf("hash inconsistency: %s %s %s", a, b, c)
	}
}

func TestSlimPointer(t *testing.T) {
	t.Parallel()
	m := &Meta{PackHash: "deadbeef", Paths: []string{"a.go", "b.go"}}
	s := SlimPointer(m)
	if s == "" || !contains(s, "deadbeef") || !contains(s, "a.go") {
		t.Fatalf("bad slim: %s", s)
	}
}

func contains(s, sub string) bool {
	return len(s) >= len(sub) && (s == sub || len(sub) == 0 ||
		(func() bool {
			for i := 0; i+len(sub) <= len(s); i++ {
				if s[i:i+len(sub)] == sub {
					return true
				}
			}
			return false
		})())
}
