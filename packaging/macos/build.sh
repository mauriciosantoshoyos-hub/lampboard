#!/bin/sh
# Build and sign Lampboard.app. Run it on a Mac with macOS 13 or later.
#
# You need: Xcode's command line tools (xcode-select --install), Go, and Python 3.11 or later.
#
#   packaging/macos/build.sh "Lampboard Self-Signed"
#
# The argument is the name of a code-signing certificate in your keychain. Make one once, in Keychain Access:
# Certificate Assistant > Create a Certificate, Identity Type "Self Signed Root", Certificate Type "Code Signing".
# Always sign with the same one, and keep a backup of it: macOS ties the Accessibility permission to it, so with a new
# certificate everyone has to allow Lampboard again.
set -eu

certificate=${1:?"Give the name of your code-signing certificate, for example: build.sh \"Lampboard Self-Signed\""}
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

echo "Signing with \"$certificate\""
codesign --force --deep --sign "$certificate" "$app/Contents/Helpers/Lampboard Editor.app"
codesign --force --sign "$certificate" --identifier io.github.lampboard.cli "$app/Contents/MacOS/lampboard"
codesign --force --sign "$certificate" --identifier io.github.lampboard "$app"
codesign --verify --deep --strict "$app"

echo "Packing"
cd "$root/dist"
ditto -c -k --keepParent Lampboard.app Lampboard.zip
echo "Done: dist/Lampboard.app, and dist/Lampboard.zip to share."
