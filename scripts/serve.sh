#!/bin/zsh
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Gateway do Nexus Platform — wrapper para launchd/execução manual.
# O segredo (chave do provider) vive em ~/.nexus-platform/secrets.env (0600),
# NUNCA neste script nem no repo. O valor só existe no processo do gateway:
# workers autenticam com token efêmero de instância (invariante nº 2).
set -e
PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
set -a
source "$HOME/.nexus-platform/secrets.env"
set +a
cd "$(dirname "$0")/.."
exec uv run uvicorn nexus_platform_server.app:create_app \
  --factory --host 127.0.0.1 --port 18900
