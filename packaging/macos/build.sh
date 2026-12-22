#!/bin/sh
# Build Lampboard.app. Run it on a Mac with macOS 13 or later.
#
# You need: Xcode's command line tools (xcode-select --install), Go, and Python 3.11 or later.
# An older Xcode is fine. Homebrew isn't needed, and on an Intel Mac it wants an Xcode that may not run there: use the
# installers from go.dev and python.org.
#
#   packaging/macos/build.sh                           for your own Mac
#   packaging/macos/build.sh "Lampboard Self-Signed"   with a certificate
#
# Without a certificate, macOS forgets that Lampboard is allowed under Accessibility every time it's built again. To
# avoid that, make a certificate once, in Keychain Access: Certificate Assistant > Create a Certificate, Identity Type
# "Self Signed Root", Certificate Type "Code Signing". Always sign with the same one, and keep a backup of it.
set -eu

certificate=${1:-}
[ "$(uname)" = Darwin ] || { echo "This only works on a Mac." >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || { echo "$1 isn't installed. Get it from $2, then open a new terminal." >&2; exit 1; }; }
xcode-select -p >/dev/null 2>&1 || { echo "Apple's build tools aren't installed. Run: xcode-select --install" >&2; exit 1; }
need go https://go.dev/dl
need python3 https://www.python.org/downloads/macos
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
  { echo "Python is too old: it has to be 3.11 or later. Get it from https://www.python.org/downloads/macos, then open a new terminal." >&2; exit 1; }

root=$(cd "$(dirname "$0")/../.." && pwd)
here="$root/packaging/macos"
work="$root/build/macos"
app="$root/dist/Lampboard.app"
export MACOSX_DEPLOYMENT_TARGET=13.0

rm -rf "$work" "$app"
mkdir -p "$work" "$app/Contents/MacOS" "$app/Contents/Helpers" "$app/Contents/Resources" \
  "$app/Contents/Library/LaunchAgents"

echo "Building the Daemon"
cd "$root"
CGO_ENABLED=1 go build -trimpath -ldflags "-s -w" -o "$app/Contents/MacOS/lampboard-daemon" ./cmd/lampboard-daemon
CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" -o "$app/Contents/MacOS/lampboard" ./cmd/lampboard

echo "Building the icon"
python3 -m venv "$work/python"
"$work/python/bin/pip" install --quiet "PySide6-Essentials>=6.5" "pyinstaller>=6"
"$work/python/bin/python" "$here/make_icon.py" "$root/packaging/linux/lampboard.svg" "$work/Lampboard.iconset"
iconutil -c icns "$work/Lampboard.iconset" -o "$app/Contents/Resources/Lampboard.icns"

echo "Building the Editor"
"$work/python/bin/pyinstaller" --noconfirm --clean --windowed --log-level WARN \
  --name "Lampboard Editor" --osx-bundle-identifier io.github.lampboard.editor \
  --icon "$app/Contents/Resources/Lampboard.icns" \
  --paths "$root/editor" \
  --add-data "$root/shared/schema:shared/schema" --add-data "$root/shared/data:shared/data" \
  --add-data "$root/editor/lampboard_editor/chevron.png:lampboard_editor" \
  --add-data "$root/editor/lampboard_editor/check.png:lampboard_editor" \
  --distpath "$work/editor" --workpath "$work/pyinstaller" --specpath "$work" \
  "$here/editor_main.py"
ditto "$work/editor/Lampboard Editor.app" "$app/Contents/Helpers/Lampboard Editor.app"

cp "$here/Info.plist" "$app/Contents/Info.plist"
cp "$here/io.github.lampboard.daemon.plist" "$app/Contents/Library/LaunchAgents/"
cp "$root/LICENSE" "$app/Contents/Resources/LICENSE.txt"
cp "$here/QT-LICENSE-NOTE.txt" "$here/licenses/LGPL-3.txt" "$here/licenses/GPL-3.txt" "$app/Contents/Resources/"

if [ -n "$certificate" ]; then
  echo "Signing with \"$certificate\""
else
  echo "Signing for this Mac only"
  certificate=-
fi
codesign --force --deep --sign "$certificate" "$app/Contents/Helpers/Lampboard Editor.app"
codesign --force --sign "$certificate" --identifier io.github.lampboard.cli "$app/Contents/MacOS/lampboard"
codesign --force --sign "$certificate" --identifier io.github.lampboard "$app"
codesign --verify --deep --strict "$app"

echo "Packing"
cd "$root/dist"
ditto -c -k --keepParent Lampboard.app Lampboard.zip
echo "Done: dist/Lampboard.app, and dist/Lampboard.zip to share."
