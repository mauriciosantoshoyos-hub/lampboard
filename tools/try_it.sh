#!/bin/sh
# Run the Daemon and the Editor from the source tree, with a pretend controller and throwaway settings.
# Usage: tools/try_it.sh [folder for the settings]
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
home=${1:-$(mktemp -d)}
export XDG_CONFIG_HOME="$home/config" XDG_STATE_HOME="$home/state" XDG_RUNTIME_DIR="$home/run"
mkdir -p "$XDG_RUNTIME_DIR" && chmod 700 "$XDG_RUNTIME_DIR"
(cd "$root" && go build -o bin/ ./cmd/...)
"$root/bin/lampboard-daemon" --simulate "$XDG_RUNTIME_DIR/controller.sock" &
daemon=$!
trap 'kill $daemon' EXIT
sleep 1
python3 "$root/tools/pretend_controller.py" "$XDG_RUNTIME_DIR/controller.sock" &
PYTHONPATH="$root/editor" python3 -m lampboard_editor
