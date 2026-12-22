#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Nexus Platform — server self-update (runs ON the Oracle a1 host, user opc,
# triggered by the systemd --user timer nexus-updater.timer every 15 min).
#
# Flow:
#   # --force: a release tag that was deleted and re-created on origin must replace the stale local one
git fetch origin --tags --force --prune
#   → newest v* tag (git tag --list 'v*' --sort=-v:refname | head -1)
#   → same as the version in .deployed-version? exit 0 SILENTLY (timer no-op)
#   → new: checkout -f of the tag → uv sync --frozen → systemctl --user restart
#     nexus-platform → health check (~90 s, curl /health)
#   → healthy: writes .deployed-version and logs success
#   → unhealthy: automatic ROLLBACK (checkout/sync/restart of the previous
#     state + health check) and exits non-zero
#
# Contracts:
#   - Non-interactive (systemd timer, no tty).
#   - NEVER touches ~/.nexus-platform (platform data) — only the checkout in
#     ~/nexus-platform. The gateway finds the data via platform.toml;
#     swapping code does not affect it.
#   - A failed restart is NOT a rollback trigger: rollback only on a failed health check (if the
#     restart returns an error the script exits non-zero with the NEW code on disk).
#   - The server has a read-only deploy key: git fetch works, downloading a
#     release asset via the API does not — hence the release is a TAG (see
#     .github/workflows/release.yml), never an asset.
#
# Timestamped log: ~/nexus-platform/.update.log (and stdout → journald).
# Overrides via environment variables: NEXUS_REPO, NEXUS_HEALTH_URL, NEXUS_UNIT, NEXUS_UNITS
# (space-separated), NEXUS_UNIT_SCOPE (user|system), NEXUS_SYNC_EXTRAS, NEXUS_HEALTH_WAIT,
# XDG_RUNTIME_DIR.

set -eu

# `git checkout` rewrites this very file mid-run; bash reads scripts incrementally, so run a
# private copy (the rest of the flow must not change underneath the interpreter).
if [ -z "${NEXUS_UPDATE_REEXEC:-}" ]; then
  _self="$(mktemp)"
  cp "$0" "$_self"
  NEXUS_UPDATE_REEXEC=1 exec bash "$_self" "$@"
fi

REPO="${NEXUS_REPO:-$HOME/nexus-platform}"            # platform checkout on the server
VERSION_FILE="$REPO/.deployed-version"                # version in production
LOG_FILE="$REPO/.update.log"
HEALTH_URL="${NEXUS_HEALTH_URL:-http://127.0.0.1:18900/health}"
UNIT="${NEXUS_UNIT:-nexus-platform}"
# Every unit restarted on deploy (space-separated), e.g. "nexus-platform nexus-platform-opex".
UNITS="${NEXUS_UNITS:-$UNIT}"
# user (Oracle: systemctl --user) | system (garoupa: system units; root, or sudo -n)
UNIT_SCOPE="${NEXUS_UNIT_SCOPE:-user}"
WAIT_SECS="${NEXUS_HEALTH_WAIT:-90}"                  # total health-check window
# systemctl --user without an open loginctl session needs the uid runtime dir (opc = 1000 → /run/user/1000)
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

# ── utilities ───────────────────────────────────────────────────────────────

# Log: timestamp in the file (.update.log) and on stdout (journald captures it for the service)
log() {
  local linha
  linha="$(date '+%Y-%m-%d %H:%M:%S') $*"
  printf '%s\n' "$linha"
  printf '%s\n' "$linha" >>"$LOG_FILE" 2>/dev/null || true
}

# uv: PATH → ~/.local/bin/uv → ~/.uv-venv/bin/uv (in that order)
find_uv() {
  if command -v uv >/dev/null 2>&1; then
    command -v uv
    return 0
  fi
  local c
  for c in "$HOME/.local/bin/uv" "$HOME/.uv-venv/bin/uv"; do
    [ -x "$c" ] && { printf '%s\n' "$c"; return 0; }
  done
  return 1
}

# Healthy within $1 seconds: curl /health, retrying every 3 s (last attempt at the end)
health_wait() {
  local deadline=$(( $(date +%s) + $1 ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    curl -fsS -m 5 "$HEALTH_URL" >/dev/null 2>&1 && return 0
    sleep 3
  done
  curl -fsS -m 5 "$HEALTH_URL" >/dev/null 2>&1
}

# Restart every configured unit in the configured scope.
restart_units() {
  local u
  for u in $UNITS; do
    case "$UNIT_SCOPE" in
      system)
        if [ "$(id -u)" -eq 0 ]; then systemctl restart "$u"; else sudo -n systemctl restart "$u"; fi ;;
      *) systemctl --user restart "$u" ;;
    esac || return 1
  done
}

# Extras to sync for a ref. Default: `--extra tts` (piper-tts, GPL-3.0, optional) — but
# only when that ref actually defines it (older tags do not, and uv errors out).
# Override with NEXUS_SYNC_EXTRAS (empty = none).
sync_extras() {
  local ref="$1"
  if [ "${NEXUS_SYNC_EXTRAS+set}" = set ]; then printf '%s' "$NEXUS_SYNC_EXTRAS"; return 0; fi
  if git show "$ref:core/pyproject.toml" 2>/dev/null | grep -qE '^tts[[:space:]]*='; then
    printf '%s' "--extra tts"
  fi
}

# Deploy a ref (v* tag or sha): checkout -f + uv sync --frozen + restart
# of the units. Does NOT do a health check or rollback — the caller decides.
deploy_ref() {
  local ref="$1" extras
  git checkout -f "$ref"
  extras="$(sync_extras "$ref")"
  # shellcheck disable=SC2086
  ( cd "$REPO" && "$UV" sync --frozen $extras )
  restart_units
}

# ── flow ────────────────────────────────────────────────────────────────────

UV="$(find_uv)" || { log "ERROR: uv not found (PATH, ~/.local/bin/uv, ~/.uv-venv/bin/uv)"; exit 1; }
[ -d "$REPO/.git" ] || { log "ERROR: $REPO is not a git checkout"; exit 1; }
cd "$REPO"

git fetch origin --tags --prune

tag="$(git tag --list 'v*' --sort=-v:refname | head -1)"
[ -n "$tag" ] || { log "ERROR: no v* tag on origin — run the release workflow (.github/workflows/release.yml) first"; exit 1; }

atual="$(cat "$VERSION_FILE" 2>/dev/null || true)"
nova="${tag#v}"

if [ "$atual" = "$nova" ]; then
  # timer no-op (runs every 15 min): silent on purpose
  exit 0
fi

# Never downgrade: a release tag is cut from a commit; if that commit's parent is already
# contained in the running checkout (e.g. a host deployed from a newer main), the tag is older.
if git rev-parse --verify --quiet "$tag^{commit}^" >/dev/null \
   && git merge-base --is-ancestor "$tag^{commit}^" HEAD 2>/dev/null; then
  log "skip $tag: the current checkout ($(git rev-parse --short HEAD)) already contains it — release a newer tag (workflow release.yml)"
  exit 0
fi

# Previous ref for rollback: the recorded version (tag v<current>); with no record
# (first deploy), goes back to the current checkout HEAD.
if [ -n "$atual" ]; then
  ref_anterior="v$atual"
else
  ref_anterior="$(git rev-parse HEAD)"
fi

git branch -f "deploy/$(git rev-parse --short HEAD)-$(date +%F)" HEAD 2>/dev/null || true
log "deploying $tag (recorded version: ${atual:-<none>}; rollback to $ref_anterior if health fails)"

if ! deploy_ref "$tag"; then
  # failed restart ≠ rollback (contract): exits with the new code on disk
  log "ERROR: checkout/uv sync/restart of $tag failed — no rollback (a failed restart is not a trigger); see journalctl --user -u $UNIT"
  exit 1
fi

if health_wait "$WAIT_SECS"; then
  printf '%s\n' "$nova" > "$VERSION_FILE"
  log "v$nova is up and healthy ($HEALTH_URL) — .deployed-version updated"
  exit 0
fi

log "HEALTH CHECK FAILED at $HEALTH_URL after deploying $tag — reverting to $ref_anterior"
if deploy_ref "$ref_anterior" && health_wait "$WAIT_SECS"; then
  # .deployed-version stays at the previous version: it is exactly the checkout state now
  log "rollback ok: $ref_anterior is up and healthy — .deployed-version stays at ${atual:-<none>}"
  exit 1
fi
log "CRITICAL: rollback to $ref_anterior did not become healthy either — manual intervention needed (journalctl --user -u $UNIT)"
exit 1
