#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Packages the Nexus extension (Chrome, MV3).
#
#   ./build.sh            uses the manifest.json version
#   ./build.sh 1.2.0      writes 1.2.0 to manifest.json and packages
#
# Output:
#   dist/nexus-chrome-<version>.zip   ready for the Chrome Web Store (and for
#                                    the gateway GET /downloads/chrome)
#   dist/unpacked/                   folder for "Load unpacked"
set -euo pipefail
cd "$(dirname "$0")"

if [[ $# -ge 1 ]]; then
  [[ "$1" =~ ^[0-9]+(\.[0-9]+){0,3}$ ]] || { echo "invalid version: $1 (use 1.2.3)" >&2; exit 2; }
  python3 - "$1" <<'PY'
import json, sys
p = "manifest.json"
m = json.load(open(p, encoding="utf-8"))
m["version"] = sys.argv[1]
open(p, "w", encoding="utf-8").write(json.dumps(m, indent=2, ensure_ascii=False) + "\n")
PY
fi

# 0. Every change to the extension code GETS A NEW VERSION (see source-state.py): Chrome only
#    updates what changes version, and Settings compares the installed one with the server one.
#    `./build.sh 1.2.0` still takes precedence on the version.
if [[ $# -ge 1 ]]; then python3 source-state.py bump explicit; else python3 source-state.py bump; fi

VERSION="$(python3 -c 'import json;print(json.load(open("manifest.json"))["version"])')"
echo "Nexus Chrome ${VERSION}"

# 1. tests (plain JS) — do not package broken code
node tests/run.mjs >/dev/null || { echo "tests failed: run 'node chrome/tests/run.mjs'" >&2; exit 1; }

# 2. package sanity: no eval and no legacy local server
if grep -rnE "\beval\(|new Function\(" --include=*.js . --exclude-dir=tests --exclude-dir=dist --exclude-dir=vendor; then
  echo "eval/new Function found" >&2; exit 1
fi
if grep -rnE "18989" --include=*.js --include=*.json --include=*.html . --exclude-dir=tests --exclude-dir=dist; then
  echo "reference to the legacy local server" >&2; exit 1
fi
for f in manifest.json panel.html panel.js plan-ui.js service-worker.js probes.js lib/client.js lib/i18n.js lib/i18n-pt.js lib/i18n-en.js lib/i18n-es.js \
         _locales/pt_BR/messages.json _locales/en/messages.json _locales/es/messages.json \
         fonts/ibm-plex-sans-latin-wght-normal.woff2 fonts/newsreader-latin-opsz-normal.woff2 \
         icons/icon16.png icons/icon48.png icons/icon128.png; do
  [[ -f "$f" ]] || { echo "missing: $f" >&2; exit 1; }
done

# 3. assemble the clean folder and the zip
rm -rf dist/unpacked "dist/nexus-chrome-${VERSION}.zip"
mkdir -p dist/unpacked
INCLUDE=(manifest.json panel.html panel.js panel.css tokens.css editorial.css \
         service-worker.js probes.js bots-ui.js plan-ui.js lib _locales fonts icons vendor)
for item in "${INCLUDE[@]}"; do cp -R "$item" dist/unpacked/; done
find dist/unpacked -name '.DS_Store' -delete

(cd dist/unpacked && find . -type f | LC_ALL=C sort | sed 's#^\./##' | zip -X -q "../nexus-chrome-${VERSION}.zip" -@)
echo "dist/nexus-chrome-${VERSION}.zip ($(du -h "dist/nexus-chrome-${VERSION}.zip" | cut -f1))"
echo "dist/unpacked/ — Load unpacked in chrome://extensions"
