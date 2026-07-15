package hashutil

import "testing"

func TestSHA256NormalizedBytesMatchesLineEndings(t *testing.T) {
	lf := []byte("package main\n\nfunc main() {}\n")
	crlf := []byte("package main\r\n\r\nfunc main() {}\r\n")
	cr := []byte("package main\r\rfunc main() {}\r")

	if got, want := SHA256NormalizedBytes(crlf), SHA256NormalizedBytes(lf); got != want {
		t.Fatalf("CRLF hash mismatch: got %s want %s", got, want)
	}
	if got, want := SHA256NormalizedBytes(cr), SHA256NormalizedBytes(lf); got != want {
		t.Fatalf("CR hash mismatch: got %s want %s", got, want)
	}
}
