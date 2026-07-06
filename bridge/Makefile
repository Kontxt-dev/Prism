BINARY=prism-bridge
CMD=./cmd/prism-bridge
VERSION=0.1.0

.PHONY: build build-all run clean tidy

## Build for current OS
build:
	go build -ldflags="-X main.version=$(VERSION)" -o dist/$(BINARY) $(CMD)

## Cross-compile for all platforms
build-all:
	GOOS=darwin  GOARCH=amd64 go build -ldflags="-X main.version=$(VERSION)" -o dist/$(BINARY)-darwin-amd64 $(CMD)
	GOOS=darwin  GOARCH=arm64 go build -ldflags="-X main.version=$(VERSION)" -o dist/$(BINARY)-darwin-arm64 $(CMD)
	GOOS=linux   GOARCH=amd64 go build -ldflags="-X main.version=$(VERSION)" -o dist/$(BINARY)-linux-amd64 $(CMD)
	GOOS=windows GOARCH=amd64 go build -ldflags="-X main.version=$(VERSION)" -o dist/$(BINARY)-windows-amd64.exe $(CMD)

## Run dev (uses localhost:8000)
run:
	go run $(CMD) start

tidy:
	go mod tidy

clean:
	rm -rf dist/
