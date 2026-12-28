#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Builds Nexus.app (standalone, single user) and its DMG.
#
#   satellite/scripts/build_standalone.sh
#
# Env: SKIP_RUNTIME=1           reuse the last build_runtime.sh output
#      NEXUS_SIGN=0             ad hoc signature (local tests only)
#      APPLE_API_KEY_PATH, APPLE_API_KEY_ID, APPLE_API_ISSUER_ID   notarize the DMG
#      BUILD_DIR                default ~/Library/Caches/nexus-standalone-build (internal disk)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BUILD_DIR="${BUILD_DIR:-$HOME/Library/Caches/nexus-standalone-build}"
RUNTIME="$BUILD_DIR/platform"
say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
command -v cmake >/dev/null || { echo "cmake is required (whisper.cpp): brew install cmake" >&2; exit 1; }

if [ "${NEXUS_SIGN:-1}" != 0 ] && [ -z "${APPLE_SIGNING_IDENTITY:-}" ]; then
  APPLE_SIGNING_IDENTITY="$(security find-identity -v -p codesigning | sed -n 's/.*"\(Developer ID Application:[^"]*\)".*/\1/p' | head -n1)"
fi
[ -n "${APPLE_SIGNING_IDENTITY:-}" ] || { APPLE_SIGNING_IDENTITY="-"; say "WARNING: ad hoc signature, not for distribution"; }
export APPLE_SIGNING_IDENTITY

[ "${SKIP_RUNTIME:-0}" = 1 ] || "$ROOT/satellite/scripts/build_runtime.sh" "$RUNTIME"
[ -x "$RUNTIME/python/bin/python3" ] || { echo "no runtime at $RUNTIME" >&2; exit 1; }

say "building the app"
export CARGO_TARGET_DIR="$BUILD_DIR/cargo"
# the notarization variables are hidden: tauri would submit the .app before the runtime is in it
(cd "$ROOT/satellite" && env -u APPLE_API_KEY_PATH -u APPLE_API_KEY_ID -u APPLE_API_KEY -u APPLE_API_ISSUER_ID -u APPLE_API_ISSUER \
  cargo tauri build --bundles app --config src-tauri/tauri.standalone.conf.json)
APP="$CARGO_TARGET_DIR/release/bundle/macos/Nexus.app"

# Copied here, not through `bundle.resources`: tauri would re-sign nothing in Resources and copy
# 10k files on every build. `-c` clones on APFS.
say "adding the runtime"
rm -rf "$APP/Contents/Resources/platform"
cp -Rc "$RUNTIME" "$APP/Contents/Resources/platform"
if [ "$APPLE_SIGNING_IDENTITY" = "-" ]; then
  codesign --force --sign - "$APP"
else
  codesign --force --options runtime --timestamp --entitlements "$ROOT/satellite/src-tauri/Entitlements.plist" \
    --sign "$APPLE_SIGNING_IDENTITY" "$APP"
fi
codesign --verify --deep --strict "$APP"

say "DMG"
VER="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$APP/Contents/Info.plist")"
DMG="$BUILD_DIR/Nexus_${VER}_aarch64.dmg"
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
cp -Rc "$APP" "$STAGE/" 2>/dev/null || cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
# Not ULFO: on macOS 27 it wrote corrupt images that Apple still accepted for notarization.
hdiutil create -volname Nexus -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
hdiutil verify "$DMG" >/dev/null
if [ "$APPLE_SIGNING_IDENTITY" != "-" ]; then
  codesign --force --timestamp --sign "$APPLE_SIGNING_IDENTITY" "$DMG"
  if [ -n "${APPLE_API_KEY_PATH:-}" ] && [ -n "${APPLE_API_KEY_ID:-}" ] && [ -n "${APPLE_API_ISSUER_ID:-}" ]; then
    say "notarizing"
    xcrun notarytool submit "$DMG" --key "$APPLE_API_KEY_PATH" --key-id "$APPLE_API_KEY_ID" --issuer "$APPLE_API_ISSUER_ID" --wait
    xcrun stapler staple "$DMG"
    hdiutil verify "$DMG" >/dev/null
  else
    say "WARNING: DMG not notarized (set APPLE_API_KEY_PATH, APPLE_API_KEY_ID, APPLE_API_ISSUER_ID)"
  fi
fi
echo "$DMG"
