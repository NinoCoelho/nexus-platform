#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Simple DMG (no Finder window styling) from the already-built .app.
# Use when `cargo tauri build --bundles dmg` hangs in a session without a
# graphical interface (Tauri's bundle_dmg.sh depends on AppleScript/Finder).
set -euo pipefail
cd "$(dirname "$0")/../src-tauri/target/release/bundle"
APP="macos/Nexus Satélite.app"
VER="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$APP/Contents/Info.plist")"
ARCH="$(uname -m | sed 's/arm64/aarch64/')"
OUT="dmg/Nexus-Satelite_${VER}_${ARCH}.dmg"
mkdir -p dmg && rm -f "$OUT"
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
cp -R "$APP" "$STAGE/"; ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "Nexus Satélite" -srcfolder "$STAGE" -ov -format UDZO "$OUT" >/dev/null
echo "$PWD/$OUT"
