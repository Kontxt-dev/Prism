package workspace

import (
	"path/filepath"
	"runtime"
	"testing"
)

func TestNormalizePath(t *testing.T) {
	tests := []struct {
		in, want string
	}{
		{"/C:/Users/dev/project", "C:/Users/dev/project"},
		{"C:\\Users\\dev\\project", "C:\\Users\\dev\\project"},
		{"  /D:/repo  ", "D:/repo"},
	}
	for _, tc := range tests {
		got := NormalizePath(tc.in)
		want := tc.want
		if runtime.GOOS != "windows" {
			want = filepath.Clean(filepath.FromSlash(want))
		}
		if got != want {
			t.Fatalf("NormalizePath(%q) = %q, want %q", tc.in, got, want)
		}
	}
}
