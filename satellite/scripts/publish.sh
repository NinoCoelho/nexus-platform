#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Satellite post-release: moves ALL installers of a version to the gateway.
#
#   satellite/scripts/publish.sh            # version = newest satellite-v* tag
#   satellite/scripts/publish.sh 0.2.0      # explicit version
#   satellite/scripts/publish.sh --no-mac   # Linux only (skip building the DMG)
#   satellite/scripts/publish.sh --keep 2   # keeps only the 2 newest versions on the gateway (default: 2)
#
# Flow (run after pushing the tag `satellite-vX.Y.Z`):
#   1. waits for CI (satellite-linux) to attach the Linux .tar.gz files to the release;
#   2. builds the Mac .app + DMG here (CI does not run macOS) and attaches it to the release (+ .sha256);
#   3. downloads everything from the release, checks SHA-256 and copies to <data_dir>/satellite-dist/
#      (the gateway only serves what is there: without this `curl | sudo sh` installs an old version);
#   4. checks via /relay/version that the gateway now announces the version.
#
# Env: NEXUS_PLATFORM_DATA_DIR (default ~/.nexus-platform), NEXUS_PLATFORM_GATEWAY (default http://localhost:18900).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DATA="${NEXUS_PLATFORM_DATA_DIR:-$HOME/.nexus-platform}"
GATEWAY="${NEXUS_PLATFORM_GATEWAY:-http://localhost:18900}"
VER=""; MAC=1; KEEP=2
while [ $# -gt 0 ]; do
  case "$1" in
    --no-mac) MAC=0; shift ;;
    --keep) KEEP="${2:?}"; shift 2 ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) VER="$1"; shift ;;
  esac
done

cd "$ROOT"
command -v gh >/dev/null || { echo "gh (GitHub CLI) is required" >&2; exit 1; }
if [ -z "$VER" ]; then
  VER="$(gh release list --limit 30 --json tagName -q '.[].tagName' | grep '^satellite-v' | sed 's/^satellite-v//' | sort -V | tail -n1)"
fi
[ -n "$VER" ] || { echo "no satellite-v* release found" >&2; exit 1; }
TAG="satellite-v$VER"
say() { printf '==> %s\n' "$*"; }
say "publishing $TAG → $DATA/satellite-dist"

# 1) wait for the Linux binaries from CI (up to ~15 min)
for i in $(seq 1 90); do
  n="$(gh release view "$TAG" --json assets -q '[.assets[].name | select(test("linux-.*\\.tar\\.gz$"))] | length' 2>/dev/null || echo 0)"
  [ "$n" -ge 2 ] && break
  [ "$i" -eq 1 ] && say "waiting for CI to attach the Linux binaries ($TAG)…"
  sleep 10
done
[ "${n:-0}" -ge 2 ] || { echo "CI did not attach the 2 Linux binaries to $TAG (see the Actions tab)" >&2; exit 1; }

# 2) Mac DMG (if the release does not have it yet)
if [ "$MAC" -eq 1 ]; then
  if gh release view "$TAG" --json assets -q '.assets[].name' | grep -q "^Nexus-Satelite_${VER}_aarch64\.dmg$"; then
    say "DMG is already in the release"
  else
    [ "$(uname -s)" = Darwin ] || { echo "DMG requires macOS (use --no-mac)" >&2; exit 1; }
    CUR="$(grep -m1 '"version"' satellite/src-tauri/tauri.conf.json | sed -E 's/.*"([0-9][^"]*)".*/\1/')"
    [ "$CUR" = "$VER" ] || { echo "tauri.conf.json is at $CUR, not $VER — check out the tag first" >&2; exit 1; }
    # Stable signature: macOS ties Accessibility/Screen Recording to the app's SIGNATURE. Ad hoc
    # (no identity) changes on every build: the toggle stays on in Settings but stops being valid and the
    # system asks again. With a Developer ID the permission survives updates.
    # NEXUS_SIGN_IDENTITY="-" (or NEXUS_SIGN=0) forces ad hoc.
    if [ "${NEXUS_SIGN:-1}" != 0 ] && [ -z "${APPLE_SIGNING_IDENTITY:-}" ]; then
      APPLE_SIGNING_IDENTITY="${NEXUS_SIGN_IDENTITY:-$(security find-identity -v -p codesigning 2>/dev/null | sed -n 's/.*"\(Developer ID Application:[^"]*\)".*/\1/p' | head -n1)}"
      [ -n "$APPLE_SIGNING_IDENTITY" ] && [ "$APPLE_SIGNING_IDENTITY" != "-" ] && export APPLE_SIGNING_IDENTITY || unset APPLE_SIGNING_IDENTITY
    fi
    if [ -n "${APPLE_SIGNING_IDENTITY:-}" ]; then say "signing with: $APPLE_SIGNING_IDENTITY"
    else say "WARNING: no signing identity — macOS will ask for Accessibility/Screen Recording again on every version"; fi
    command -v cmake >/dev/null || { echo "cmake is required (whisper.cpp for local meeting transcription): brew install cmake" >&2; exit 1; }
    say "building the Mac .app"
    (cd satellite && cargo tauri build --bundles app)
    DMG="$(bash satellite/scripts/make_dmg.sh)"
    # Sign + notarize + staple the DMG itself (the .app inside is already signed by tauri).
    # Needs the App Store Connect API key: APPLE_API_KEY_PATH, APPLE_API_KEY_ID, APPLE_API_ISSUER_ID.
    if [ -n "${APPLE_SIGNING_IDENTITY:-}" ] && [ -n "${APPLE_API_KEY_PATH:-}" ] && [ -n "${APPLE_API_KEY_ID:-}" ] && [ -n "${APPLE_API_ISSUER_ID:-}" ]; then
      say "signing + notarizing the DMG"
      codesign --force --timestamp --sign "$APPLE_SIGNING_IDENTITY" "$DMG"
      xcrun notarytool submit "$DMG" --key "$APPLE_API_KEY_PATH" --key-id "$APPLE_API_KEY_ID" --issuer "$APPLE_API_ISSUER_ID" --wait
      xcrun stapler staple "$DMG"
    else
      say "WARNING: DMG not notarized (set APPLE_API_KEY_PATH, APPLE_API_KEY_ID, APPLE_API_ISSUER_ID)"
    fi
    (cd "$(dirname "$DMG")" && shasum -a 256 "$(basename "$DMG")" > "$(basename "$DMG").sha256")
    gh release upload "$TAG" "$DMG" "$DMG.sha256" --clobber
  fi
fi

# 3) download, verify and copy to the gateway
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
gh release download "$TAG" --dir "$TMP" -p "nexus-satellite-${VER}-linux-*" -p "Nexus-Satelite_${VER}_*"
mkdir -p "$DATA/satellite-dist"
cd "$TMP"
for f in $(ls | grep -v '\.sha256$'); do
  [ -f "$f.sha256" ] || { echo "no .sha256 for $f" >&2; exit 1; }
  [ "$(awk '{print $1}' "$f.sha256")" = "$(shasum -a 256 "$f" | awk '{print $1}')" ] || { echo "hash mismatch: $f" >&2; exit 1; }
  cp "$f" "$DATA/satellite-dist/"; say "copied $f"
done

# prune: keep the N newest versions of each kind
cd "$DATA/satellite-dist"
for pat in 'nexus-satellite-*-linux-x86_64.tar.gz' 'nexus-satellite-*-linux-aarch64.tar.gz' 'Nexus-Satelite_*_aarch64.dmg'; do
  # shellcheck disable=SC2012,SC2086
  ls $pat 2>/dev/null | sort -V | awk -v k="$KEEP" '{a[NR]=$0} END{for(i=1;i<=NR-k;i++)print a[i]}' | while read -r old; do rm -f "$old"; say "removed $old"; done
done

# 4) check the gateway
GOT="$(curl -fsS -m 10 "$GATEWAY/relay/version" | python3 -c 'import sys,json;print(json.load(sys.stdin)["latest_app_version"])' || true)"
if [ "$GOT" = "$VER" ]; then say "ok: gateway announces $VER"
else echo "WARNING: gateway ($GATEWAY) announces '${GOT:-?}', expected $VER" >&2; exit 1; fi
