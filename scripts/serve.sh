#!/bin/zsh
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Nexus Platform gateway — wrapper for launchd/manual execution.
# The secret (provider key) lives in ~/.nexus-platform/secrets.env (0600),
# NEVER in this script or in the repo. The value only exists in the gateway process:
# workers authenticate with an ephemeral per-instance token (invariant #2).
set -e
PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
set -a
source "$HOME/.nexus-platform/secrets.env"
set +a
cd "$(dirname "$0")/.."
exec uv run uvicorn nexus_platform_server.app:create_app \
  --factory --host 127.0.0.1 --port 18900
