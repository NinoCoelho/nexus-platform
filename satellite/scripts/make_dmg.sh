#!/usr/bin/env bash
# DMG simples (sem estilizar a janela do Finder) a partir do .app já gerado.
# Use quando o `cargo tauri build --bundles dmg` travar em sessão sem interface
# gráfica (o bundle_dmg.sh do Tauri depende de AppleScript/Finder).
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
