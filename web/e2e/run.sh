#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Sobe o worker de teste (18999) e o vite (5199) — portas próprias, nunca o gateway real — roda o e2e e derruba só o que subiu.
set -u
cd "$(dirname "$0")/.."
API_PORT="${E2E_API_PORT:-18999}"; VITE_PORT="${E2E_VITE_PORT:-5199}"; export E2E_OUT="${E2E_OUT:-/tmp/wf-e2e}"
mkdir -p "$E2E_OUT"
for p in "$API_PORT" "$VITE_PORT"; do
  if lsof -i ":$p" -sTCP:LISTEN >/dev/null 2>&1; then echo "porta $p ocupada; abortando" >&2; exit 2; fi
done
(cd ../core && exec uv run python ../web/e2e/wf_server.py "$API_PORT") >"$E2E_OUT/server.log" 2>&1 & SRV=$!
NEXUS_PLATFORM_GATEWAY="http://127.0.0.1:$API_PORT" npx vite --port "$VITE_PORT" --strictPort >"$E2E_OUT/vite.log" 2>&1 & VITE=$!
trap 'kill $SRV $VITE 2>/dev/null; pkill -P $SRV 2>/dev/null; pkill -P $VITE 2>/dev/null' EXIT
for _ in $(seq 1 60); do
  curl -sf "http://127.0.0.1:$API_PORT/__calls" >/dev/null && curl -sf "http://localhost:$VITE_PORT/" >/dev/null && break; sleep 1
done
node e2e/workflows.e2e.mjs
