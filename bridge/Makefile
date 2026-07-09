BINARY=prism-bridge
CMD=./cmd/prism-bridge
VERSION=0.3.0

.PHONY: build build-all build-local run tidy install-dev

## Build for current OS → dist/
build-local:
	@mkdir -p dist
	go build -ldflags="-X main.version=$(VERSION)" -o dist/prism-bridge-$(shell go env GOOS)-$(shell go env GOARCH) ./cmd/prism-bridge
	@ln -sf prism-bridge-$(shell go env GOOS)-$(shell go env GOARCH) dist/prism-bridge 2>/dev/null || cp dist/prism-bridge-* dist/prism-bridge

build: build-local

## Cross-compile for all platforms
build-all:
	@mkdir -p dist
	GOOS=darwin  GOARCH=arm64 go build -ldflags="-X main.version=$(VERSION)" -o dist/prism-bridge-darwin-arm64 ./cmd/prism-bridge
	GOOS=darwin  GOARCH=amd64 go build -ldflags="-X main.version=$(VERSION)" -o dist/prism-bridge-darwin-amd64 ./cmd/prism-bridge
	GOOS=linux   GOARCH=amd64 go build -ldflags="-X main.version=$(VERSION)" -o dist/prism-bridge-linux-amd64 ./cmd/prism-bridge
	GOOS=windows GOARCH=amd64 go build -ldflags="-X main.version=$(VERSION)" -o dist/prism-bridge-windows-amd64.exe ./cmd/prism-bridge

## Dev: build + install to ~/.prism/bin + start daemon
install-dev: build-local
	./dist/prism-bridge-$(shell go env GOOS)-$(shell go env GOARCH) install || ./dist/prism-bridge install

run:
	go run ./cmd/prism-bridge daemon

tidy:
	go mod tidy

clean:
	rm -rf dist/

