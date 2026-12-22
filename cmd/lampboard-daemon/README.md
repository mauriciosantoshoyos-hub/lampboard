# lampboard-daemon

The background program. The spec is `lampboard-detailed-spec.md`.

    go build -o bin/ ./cmd/...
    bin/lampboard-daemon                          # the real controller
    bin/lampboard-daemon --simulate /tmp/c.sock   # a pretend one: python3 tools/pretend_controller.py /tmp/c.sock
    bin/lampboard restart                         # also start, stop and status
    bin/lampboard reload                          # after editing a file by hand
    go test -race ./...
    LAMPBOARD_SOAK=24h go test -timeout 0 -run Soak ./internal/shell
