#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Brings a clean machine up, ready to restore a Nexus instance.
#
#   restore.sh --ref vX.Y.Z                      install and start; restore in the browser
#   restore.sh --ref vX.Y.Z --from DIR --id ID --key KIT
#                                                restore a local backup, then start
#
# Options: --dir DIR (checkout, default ./nexus-platform), --home DIR (data,
# default ~/.nexus-platform), --port N (18900), --host H (127.0.0.1), --repo URL, --no-start.
# Use the version shown in the backup history: older code refuses a newer backup.

set -euo pipefail

REPO="https://github.com/NinoCoelho/nexus-platform.git"
DIR="$PWD/nexus-platform"
HOME_DIR="${NEXUS_PLATFORM_HOME:-$HOME/.nexus-platform}"
REF="" FROM="" ID="" KEY="" PORT=18900 HOST=127.0.0.1 START=1

while [ $# -gt 0 ]; do
  case "$1" in
    --ref) REF="$2"; shift ;;
    --from) FROM="$2"; shift ;;
    --id) ID="$2"; shift ;;
    --key) KEY="$2"; shift ;;
    --dir) DIR="$2"; shift ;;
    --home) HOME_DIR="$2"; shift ;;
    --port) PORT="$2"; shift ;;
    --host) HOST="$2"; shift ;;
    --repo) REPO="$2"; shift ;;
    --no-start) START=0 ;;
    -h | --help) sed -n '7,17p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done

command -v git >/dev/null || { echo "install git first" >&2; exit 1; }
if ! command -v uv >/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  PATH="$HOME/.local/bin:$PATH"
fi

[ -d "$DIR/.git" ] || git clone "$REPO" "$DIR"
if [ -n "$REF" ]; then
  git -C "$DIR" fetch --tags origin
  git -C "$DIR" checkout "$REF"
fi
(cd "$DIR" && uv sync --frozen)
if [ ! -f "$DIR/web/dist/index.html" ]; then
  # release tags ship web/dist; a branch checkout has to build it
  (cd "$DIR/web" && npm ci && npm run build)
fi

if [ -n "$ID" ]; then
  [ -n "$FROM" ] && [ -n "$KEY" ] || { echo "--id needs --from and --key" >&2; exit 2; }
  "$DIR/.venv/bin/nexus-platform-backup" --home "$HOME_DIR" restore "$ID" --dir "$FROM" --key "$KEY"
fi

[ "$START" -eq 1 ] || exit 0
"$DIR/scripts/nexus.sh" start --home "$HOME_DIR" --port "$PORT" --host "$HOST"
curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null
curl -fsS -o /dev/null "http://127.0.0.1:$PORT/"
echo
echo "Nexus is up on http://127.0.0.1:$PORT"
[ -n "$ID" ] || echo "Open it and choose 'Restore from a backup'."
echo "To run it as a service and schedule backups: see docs/backup-restore.md"
