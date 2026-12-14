#!/usr/bin/env bash
# build_mac.sh - builds MediaKit.app and a MediaKit.dmg installer.
#
# Run this on your Mac, from the folder that contains mediakit.py and mediakit_app.py:
#     chmod +x build_mac.sh
#     ./build_mac.sh /path/to/ffmpeg
#
# Use a STATIC ffmpeg build (a single binary with no Homebrew libraries).
# Static builds are available from evermeet.cx (Intel) and osxexperts.net.
# If your ffmpeg comes with a libs/ folder beside it (from dylibbundler), that
# folder is bundled too.
#
# Build on the same kind of Mac you are shipping to: an Apple Silicon Mac makes
# an arm64 app, an Intel Mac makes an x86_64 app.

set -euo pipefail

FFMPEG="${1:?Usage: ./build_mac.sh /path/to/ffmpeg}"
cd "$(dirname "$0")"

if [[ ! -x "$FFMPEG" ]]; then
    echo "ffmpeg not found or not executable: $FFMPEG"
    exit 1
fi

if otool -L "$FFMPEG" | grep -qE "/opt/homebrew|/usr/local/(Cellar|opt)"; then
    echo "That ffmpeg depends on Homebrew libraries and will not run on other Macs."
    echo "Download a static build (evermeet.cx or osxexperts.net) and try again."
    exit 1
fi

if [[ ! -f mediakit.py || ! -f mediakit_app.py ]]; then
    echo "mediakit.py and mediakit_app.py must be in this folder."
    exit 1
fi

echo "==> Setting up build environment"
python3 -m venv .buildenv
# shellcheck disable=SC1091
source .buildenv/bin/activate
pip install --upgrade pip pyinstaller certifi pywebview

echo "==> Fetching the latest yt-dlp"
mkdir -p build-inputs
curl -fL "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_macos" -o build-inputs/yt-dlp
chmod +x build-inputs/yt-dlp
build-inputs/yt-dlp --version

echo "==> Building MediaKit.app"
rm -rf build dist
LIBS_DIR="$(dirname "$FFMPEG")/libs"
EXTRA=()
if [[ -d "$LIBS_DIR" ]]; then
    EXTRA=(--add-data "$LIBS_DIR:libs")   # libraries bundled by dylibbundler
fi
pyinstaller --noconfirm --windowed --name MediaKit \
    --icon assets/MediaKit.icns \
    --collect-all webview \
    --collect-data certifi \
    --add-data "web:web" \
    --add-binary "$FFMPEG:." \
    --add-binary "build-inputs/yt-dlp:." \
    ${EXTRA[@]+"${EXTRA[@]}"} \
    mediakit_app.py

echo "==> Creating MediaKit.dmg"
STAGE="$(mktemp -d)"
cp -R "dist/MediaKit.app" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "MediaKit" -srcfolder "$STAGE" -ov -format UDZO "dist/MediaKit.dmg"
rm -rf "$STAGE"

echo
echo "Done: dist/MediaKit.dmg"
echo "First launch on another Mac: right-click MediaKit and choose Open,"
echo "then confirm. macOS shows this warning because the app is not signed"
echo "with an Apple Developer ID."
