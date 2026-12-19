#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Empacota a extensão Nexus (Chrome, MV3).
#
#   ./build.sh            usa a versão do manifest.json
#   ./build.sh 1.2.0      grava 1.2.0 no manifest.json e empacota
#
# Saída:
#   dist/nexus-chrome-<versão>.zip   pronto para a Chrome Web Store (e para
#                                    GET /downloads/chrome do gateway)
#   dist/unpacked/                   pasta para "Carregar sem compactação"
set -euo pipefail
cd "$(dirname "$0")"

if [[ $# -ge 1 ]]; then
  [[ "$1" =~ ^[0-9]+(\.[0-9]+){0,3}$ ]] || { echo "versão inválida: $1 (use 1.2.3)" >&2; exit 2; }
  python3 - "$1" <<'PY'
import json, sys
p = "manifest.json"
m = json.load(open(p, encoding="utf-8"))
m["version"] = sys.argv[1]
open(p, "w", encoding="utf-8").write(json.dumps(m, indent=2, ensure_ascii=False) + "\n")
PY
fi

# 0. Cada mudança no código da extensão GANHA UMA VERSÃO nova (ver source-state.py): o Chrome só
#    atualiza o que muda de versão e Configurações compara a instalada com a do servidor.
#    `./build.sh 1.2.0` continua mandando na versão.
if [[ $# -ge 1 ]]; then python3 source-state.py bump explicit; else python3 source-state.py bump; fi

VERSION="$(python3 -c 'import json;print(json.load(open("manifest.json"))["version"])')"
echo "Nexus Chrome ${VERSION}"

# 1. testes (JS puro) — não empacota código quebrado
node tests/run.mjs >/dev/null || { echo "testes falharam: rode 'node chrome/tests/run.mjs'" >&2; exit 1; }

# 2. sanidade do pacote: sem eval e sem o servidor local legado
if grep -rnE "\beval\(|new Function\(" --include=*.js . --exclude-dir=tests --exclude-dir=dist --exclude-dir=vendor; then
  echo "eval/new Function encontrado" >&2; exit 1
fi
if grep -rnE "18989" --include=*.js --include=*.json --include=*.html . --exclude-dir=tests --exclude-dir=dist; then
  echo "referência ao servidor local legado" >&2; exit 1
fi
for f in manifest.json panel.html panel.js service-worker.js probes.js lib/client.js lib/i18n.js lib/i18n-pt.js lib/i18n-en.js lib/i18n-es.js \
         _locales/pt_BR/messages.json _locales/en/messages.json _locales/es/messages.json \
         fonts/ibm-plex-sans-latin-wght-normal.woff2 fonts/newsreader-latin-opsz-normal.woff2 \
         icons/icon16.png icons/icon48.png icons/icon128.png; do
  [[ -f "$f" ]] || { echo "faltando: $f" >&2; exit 1; }
done

# 3. monta a pasta limpa e o zip
rm -rf dist/unpacked "dist/nexus-chrome-${VERSION}.zip"
mkdir -p dist/unpacked
INCLUDE=(manifest.json panel.html panel.js panel.css tokens.css editorial.css \
         service-worker.js probes.js bots-ui.js lib _locales fonts icons vendor)
for item in "${INCLUDE[@]}"; do cp -R "$item" dist/unpacked/; done
find dist/unpacked -name '.DS_Store' -delete

(cd dist/unpacked && find . -type f | LC_ALL=C sort | sed 's#^\./##' | zip -X -q "../nexus-chrome-${VERSION}.zip" -@)
echo "dist/nexus-chrome-${VERSION}.zip ($(du -h "dist/nexus-chrome-${VERSION}.zip" | cut -f1))"
echo "dist/unpacked/ — Carregar sem compactação em chrome://extensions"
